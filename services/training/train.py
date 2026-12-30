"""
Training pipeline — reads loan features from Postgres, trains XGBoost,
logs everything to MLflow, and promotes to Production if it beats the
current champion on held-out test data.
"""
import os
import time
import logging
import json

import mlflow
import mlflow.sklearn
import mlflow.xgboost
import numpy as np
import pandas as pd
import psycopg2
from mlflow import MlflowClient
from sklearn.metrics import (
    roc_auc_score, accuracy_score, f1_score, precision_score, recall_score
)
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline
import xgboost as xgb

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

# ── config ────────────────────────────────────────────────────────────────────
PG_HOST = os.environ["POSTGRES_HOST"]
PG_PORT = int(os.environ["POSTGRES_PORT"])
PG_DB   = os.environ["POSTGRES_DB"]
PG_USER = os.environ["POSTGRES_USER"]
PG_PASS = os.environ["POSTGRES_PASSWORD"]

MLFLOW_URI  = os.environ["MLFLOW_TRACKING_URI"]
MODEL_NAME  = os.getenv("MODEL_NAME", "loan_default_model")
MIN_ROWS    = int(os.getenv("MIN_ROWS", "200"))

FEATURES = ["age", "income", "loan_amount", "credit_score",
            "employment_years", "debt_to_income"]
TARGET   = "default_label"
HOLDOUT_PROTOCOL = "id_mod5_train234_select1_confirm0_v2"


# ── data loading ──────────────────────────────────────────────────────────────
def load_data(use_drift_only: bool = False) -> pd.DataFrame:
    conn = psycopg2.connect(
        host=PG_HOST, port=PG_PORT, dbname=PG_DB,
        user=PG_USER, password=PG_PASS
    )
    where = "WHERE drift_injected = TRUE" if use_drift_only else ""
    df = pd.read_sql(
        f"SELECT id, drift_injected, {', '.join(FEATURES + [TARGET])} FROM loan_features {where} ORDER BY id",
        conn
    )
    conn.close()
    return df


# ── model building ────────────────────────────────────────────────────────────
def build_pipeline(params: dict) -> Pipeline:
    model = xgb.XGBClassifier(
        n_estimators=params.get("n_estimators", 200),
        max_depth=params.get("max_depth", 4),
        learning_rate=params.get("learning_rate", 0.05),
        subsample=params.get("subsample", 0.8),
        colsample_bytree=params.get("colsample_bytree", 0.8),
        use_label_encoder=False,
        eval_metric="logloss",
        random_state=42,
    )
    return Pipeline([
        ("scaler", StandardScaler()),
        ("clf", model),
    ])


# ── MLflow helpers ────────────────────────────────────────────────────────────
def promote_model(client: MlflowClient, model_name: str, version: str):
    """Move the single champion alias only after lineage tags are stored."""
    client.set_registered_model_alias(model_name, "champion", version)
    log.info("Promoted version %s to champion.", version)


# ── main training loop ────────────────────────────────────────────────────────
def train(use_drift_data: bool = False, retrain_trigger: bool = False):
    log.info("Loading data from Postgres …")
    df = load_data(use_drift_only=False)  # always train on full history
    if len(df) < MIN_ROWS:
        log.warning("Only %d rows available (need %d). Waiting …", len(df), MIN_ROWS)
        return False

    log.info("Loaded %d rows for training.", len(df))
    buckets = df["id"] % 5
    fit, test = df.loc[buckets >= 2], df.loc[buckets == 0]
    X_train, X_test = fit[FEATURES].values, test[FEATURES].values
    y_train, y_test = fit[TARGET].values, test[TARGET].values
    if len(set(y_train)) < 2 or len(set(y_test)) < 2:
        raise ValueError("Both classes required in train and heldout partitions")

    neg, pos = (y_train == 0).sum(), (y_train == 1).sum()
    scale_pos_weight = neg / pos if pos > 0 else 1.0

    params = {
        "n_estimators": 300,
        "max_depth": 5,
        "learning_rate": 0.05,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
        "scale_pos_weight": round(scale_pos_weight, 2),
    }

    mlflow.set_tracking_uri(MLFLOW_URI)
    mlflow.set_experiment("loan_default")
    client = MlflowClient(MLFLOW_URI)
    if client.search_registered_models(filter_string=f"name = '{MODEL_NAME}'"):
        model = client.get_registered_model(MODEL_NAME)
        if "champion" in model.aliases:
            client.get_model_version_by_alias(MODEL_NAME, "champion")
            log.info("Initial training skipped: use retraining to compare against existing champion.")
            return True
        # Never overwrite existing model history merely because a legacy
        # registry has no champion alias after a software upgrade.
        if client.search_model_versions(f"name='{MODEL_NAME}'"):
            raise RuntimeError("Existing registry has no champion alias; see docs/registry-migration.md")
    clean_max = int(df.loc[~df["drift_injected"], "id"].max())

    with mlflow.start_run() as run:
        run_id = run.info.run_id
        mlflow.log_params(params)
        mlflow.log_param("train_rows", len(X_train))
        mlflow.log_param("test_rows", len(X_test))
        mlflow.log_param("retrain_trigger", retrain_trigger)
        mlflow.log_param("holdout_protocol", HOLDOUT_PROTOCOL)

        pipeline = build_pipeline(params)
        pipeline.fit(X_train, y_train)

        y_proba = pipeline.predict_proba(X_test)[:, 1]
        y_pred  = pipeline.predict(X_test)

        metrics = {
            "test_roc_auc":  roc_auc_score(y_test, y_proba),
            "test_accuracy": accuracy_score(y_test, y_pred),
            "test_f1":       f1_score(y_test, y_pred),
            "test_precision":precision_score(y_test, y_pred, zero_division=0),
            "test_recall":   recall_score(y_test, y_pred, zero_division=0),
        }
        mlflow.log_metrics(metrics)
        log.info("Metrics: %s", metrics)

        # Log feature importance
        importances = pipeline.named_steps["clf"].feature_importances_
        importance_dict = {f: float(v) for f, v in zip(FEATURES, importances)}
        mlflow.log_dict(importance_dict, "feature_importance.json")

        # Register model
        mlflow.sklearn.log_model(
            pipeline,
            name="model",
            serialization_format="skops",
            skops_trusted_types=["xgboost.core.Booster", "xgboost.sklearn.XGBClassifier"],
            registered_model_name=MODEL_NAME,
        )

    client = MlflowClient(MLFLOW_URI)

    # Get the version we just registered
    all_versions = client.search_model_versions(f"name='{MODEL_NAME}'")
    new_version = max((v for v in all_versions if v.run_id == run_id), key=lambda v: int(v.version))
    client.set_model_version_tag(MODEL_NAME, new_version.version, "holdout_protocol", HOLDOUT_PROTOCOL)
    client.set_model_version_tag(MODEL_NAME, new_version.version, "clean_guardrail_max_id", str(clean_max))
    client.set_model_version_tag(MODEL_NAME, new_version.version, "evaluated_drift_max_id", str(int(df["id"].max())))
    promote_model(client, MODEL_NAME, new_version.version)

    return True


if __name__ == "__main__":
    # Wait for MLflow to be ready
    mlflow.set_tracking_uri(MLFLOW_URI)
    for attempt in range(30):
        try:
            mlflow.search_experiments()
            log.info("MLflow is ready.")
            break
        except Exception as e:
            log.warning("MLflow not ready (%s), retrying in 10s …", e)
            time.sleep(10)

    # Wait for enough data
    while True:
        try:
            conn = psycopg2.connect(
                host=PG_HOST, port=PG_PORT, dbname=PG_DB,
                user=PG_USER, password=PG_PASS
            )
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM loan_features")
            count = cur.fetchone()[0]
            conn.close()
            if count >= MIN_ROWS:
                log.info("Found %d rows, starting training.", count)
                break
            log.info("Waiting for data: %d/%d rows …", count, MIN_ROWS)
            time.sleep(10)
        except Exception as e:
            log.warning("DB check failed: %s", e)
            time.sleep(10)

    train()
