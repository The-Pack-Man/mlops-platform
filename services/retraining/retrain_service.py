"""
Retraining trigger service.
  GET  /health  — liveness
  POST /retrain — kick off a new training run (idempotent: ignores if already running)
  GET  /status  — last retraining job status
"""
import os
import time
import threading
import logging

import mlflow
import mlflow.pyfunc
import mlflow.sklearn
import numpy as np
import pandas as pd
import psycopg2
import xgboost as xgb
from fastapi import FastAPI, BackgroundTasks
from mlflow import MlflowClient
from sklearn.metrics import roc_auc_score, accuracy_score, f1_score, precision_score, recall_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

MLFLOW_URI  = os.environ["MLFLOW_TRACKING_URI"]
MODEL_NAME  = os.getenv("MODEL_NAME", "loan_default_model")
SERVING_URL = os.getenv("SERVING_URL", "http://serving:8000")

PG_HOST = os.environ["POSTGRES_HOST"]
PG_PORT = int(os.environ["POSTGRES_PORT"])
PG_DB   = os.environ["POSTGRES_DB"]
PG_USER = os.environ["POSTGRES_USER"]
PG_PASS = os.environ["POSTGRES_PASSWORD"]

FEATURES = ["age", "income", "loan_amount", "credit_score",
            "employment_years", "debt_to_income"]
TARGET   = "default_label"

app = FastAPI(title="Retraining Service")

_status_lock   = threading.Lock()
_retraining    = False
_last_status   = {"status": "idle", "last_run": None, "result": None}


def get_pg():
    return psycopg2.connect(
        host=PG_HOST, port=PG_PORT, dbname=PG_DB,
        user=PG_USER, password=PG_PASS
    )


HOLDOUT_PROTOCOL = "id_mod5_train234_select1_confirm0_v2"
from experiments.evaluation import paired_evaluate, decide, MIN_COHORT_ROWS, MIN_CLASS_ROWS, BOOTSTRAPS, rank_eligible_candidates


def counts(rows):
    y = rows[TARGET].to_numpy()
    return {"rows": len(y), "positive": int(y.sum()), "negative": int((y == 0).sum())}


def enough(c):
    return c["rows"] >= MIN_COHORT_ROWS and min(c["positive"], c["negative"]) >= MIN_CLASS_ROWS


def evaluate(rows, old, new, seed):
    X, y = rows[FEATURES].values, rows[TARGET].values
    return paired_evaluate(y, old.predict_proba(X)[:, 1], new.predict_proba(X)[:, 1], rng=np.random.default_rng(seed))


def get_cohorts(client, df):
    champion = client.get_model_version_by_alias(MODEL_NAME, "champion")
    old_version = str(champion.version)
    if champion.tags.get("holdout_protocol") != HOLDOUT_PROTOCOL:
        raise ValueError("Champion lacks compatible holdout lineage; automatic promotion blocked")
    clean_max = int(champion.tags["clean_guardrail_max_id"])
    cutoff = max(int(v.tags.get("evaluated_drift_max_id", "0"))
                 for v in client.search_model_versions(f"name='{MODEL_NAME}'")
                 if v.tags.get("holdout_protocol") == HOLDOUT_PROTOCOL)
    cohorts = {}
    for name, bucket in [("selection", 1), ("confirmation", 0)]:
        rows = df[df["id"] % 5 == bucket]
        cohorts[name] = {"clean": rows[(~rows.drift_injected) & (rows.id <= clean_max)],
                         "drift": rows[rows.drift_injected & (rows.id > cutoff)]}
    return old_version, clean_max, cutoff, cohorts


def log_metrics(prefix, pair):
    for cohort, measurements in pair.items():
        for metric, values in measurements.items():
            for field, value in values.items():
                mlflow.log_metric(f"{prefix}_{cohort}_{metric}_{field}", value)


def do_retrain():
    global _retraining, _last_status
    with _status_lock:
        _retraining = True
        _last_status = {"status":"running", "last_run":time.strftime("%Y-%m-%dT%H:%M:%SZ"), "result":None}
    try:
        conn = get_pg()
        try:
            df = pd.read_sql(f"SELECT id, drift_injected, {', '.join(FEATURES+[TARGET])} FROM loan_features ORDER BY id", conn)
        finally:
            conn.close()
        mlflow.set_tracking_uri(MLFLOW_URI)
        mlflow.set_experiment("loan_default_retrain")
        client = MlflowClient(MLFLOW_URI)
        version, clean_max, cutoff, cohorts = get_cohorts(client, df)
        sizes = {k:{name:counts(rows) for name, rows in pair.items()} for k,pair in cohorts.items()}
        evidence = {"champion_version":version,"holdout_protocol":HOLDOUT_PROTOCOL,"prior_drift_cutoff_id":cutoff,
                    "clean_guardrail_max_id":clean_max,"cohorts":sizes,"bootstrap_repeats":BOOTSTRAPS,
                    "decision":"hold_old_model","promoted":False}
        with mlflow.start_run(run_name="challenger_search"):
            if not all(enough(c) for pair in sizes.values() for c in pair.values()):
                evidence["reason"] = "insufficient_fresh_holdout"
            else:
                champion = mlflow.sklearn.load_model(f"models:/{MODEL_NAME}/{version}")
                fit = df[df.id % 5 >= 2]
                X, y = fit[FEATURES].values, fit[TARGET].values
                if len(set(y)) < 2: raise ValueError("Training requires both classes")
                weight = float((y==0).sum()/(y==1).sum())
                shared = {"n_estimators":300,"learning_rate":0.05,"subsample":0.8,"colsample_bytree":0.8}
                recipes = {"original_weighted":{**shared,"max_depth":5,"scale_pos_weight":round(weight,2)},
                           "unweighted":{**shared,"max_depth":5,"scale_pos_weight":1.0},
                           "shallow_regularized":{**shared,"max_depth":2,"scale_pos_weight":1.0,"reg_lambda":5.0}}
                evaluated_max = max(int(pair["drift"].id.max()) for pair in cohorts.values())
                evidence["evaluated_drift_max_id"] = evaluated_max
                selection_metrics, trained, trials = {}, {}, {}
                for candidate, params in recipes.items():
                    with mlflow.start_run(run_name=candidate,nested=True) as trial:
                        mlflow.log_params(params)
                        try:
                            model=xgb.XGBClassifier(**params,use_label_encoder=False,eval_metric="logloss",random_state=42)
                            pipeline=Pipeline([("scaler",StandardScaler()),("clf",model)])
                            t=time.perf_counter(); pipeline.fit(X,y); duration=time.perf_counter()-t
                            pair={"clean":evaluate(cohorts["selection"]["clean"],champion,pipeline,42),
                                  "drift":evaluate(cohorts["selection"]["drift"],champion,pipeline,43)}
                            log_metrics("selection",pair); mlflow.log_metric("fit_seconds",duration)
                            mlflow.sklearn.log_model(pipeline,name="model",serialization_format="skops",
                                                     skops_trusted_types=["xgboost.core.Booster", "xgboost.sklearn.XGBClassifier"],
                                                     registered_model_name=MODEL_NAME)
                            versions=client.search_model_versions(f"name='{MODEL_NAME}'")
                            v=str(max((v for v in versions if v.run_id==trial.info.run_id),key=lambda v:int(v.version)).version)
                            client.set_model_version_tag(MODEL_NAME,v,"holdout_protocol",HOLDOUT_PROTOCOL)
                            client.set_model_version_tag(MODEL_NAME,v,"clean_guardrail_max_id",str(clean_max))
                            client.set_model_version_tag(MODEL_NAME,v,"candidate_status","evaluated_selection")
                            trained[candidate]=(pipeline,v);selection_metrics[candidate]=pair
                            result={"params":params,"fit_seconds":duration,"version":v,"selection":pair,"guardrails":decide(pair["clean"],pair["drift"])}
                        except Exception as exc:
                            result={"params":params,"error":str(exc),"eligible":False}
                        mlflow.log_dict(result,"trial_decision.json"); trials[candidate]=result
                ranking=rank_eligible_candidates(selection_metrics); evidence.update({"trials":trials,"selection":ranking})
                finalist=ranking["selected"]
                if finalist is None:
                    evidence["reason"]="no_validation_candidate_passed"
                else:
                    pipeline,v=trained[finalist]
                    pair={"clean":evaluate(cohorts["confirmation"]["clean"],champion,pipeline,44),
                          "drift":evaluate(cohorts["confirmation"]["drift"],champion,pipeline,45)}
                    decision=decide(pair["clean"],pair["drift"]); log_metrics("confirmation",pair)
                    evidence.update({"finalist":finalist,"version":v,"confirmation":pair,"gates":decision["gates"],"decision":decision["recommendation"]})
                    if decision["recommendation"]=="candidate_eligible_for_next_review":
                        client.set_model_version_tag(MODEL_NAME,v,"evaluated_drift_max_id",str(evaluated_max))
                        client.set_registered_model_alias(MODEL_NAME,"champion",v)
                        evidence["promoted"]=True
                        try:
                            import requests
                            response=requests.post(f"{SERVING_URL}/reload",timeout=10);response.raise_for_status()
                            evidence["serving_reloaded"]=True
                        except Exception as exc:
                            evidence.update({"serving_reloaded":False,"reload_error":str(exc)})
                client.set_model_version_tag(MODEL_NAME,version,"evaluated_drift_max_id",str(evaluated_max))
            mlflow.log_param("decision",evidence["decision"])
            mlflow.log_dict(evidence,"experiment_decision.json")
            mlflow.log_dict(evidence,"promotion_result.json")
        with _status_lock:
            _last_status={"status":"completed","last_run":time.strftime("%Y-%m-%dT%H:%M:%SZ"),"result":evidence}
    except Exception as exc:
        log.exception("Retraining failed: %s",exc)
        with _status_lock:
            _last_status={"status":"failed","last_run":time.strftime("%Y-%m-%dT%H:%M:%SZ"),"result":{"error":str(exc)}}
    finally:
        with _status_lock:
            _retraining=False


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/retrain")
def trigger_retrain(background_tasks: BackgroundTasks):
    global _retraining
    with _status_lock:
        if _retraining:
            return {"status": "already_running"}
        _retraining = True
    background_tasks.add_task(do_retrain)
    return {"status": "triggered"}


@app.get("/status")
def get_status():
    with _status_lock:
        return dict(_last_status)
