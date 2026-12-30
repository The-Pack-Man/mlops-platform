"""A predeclared, paired offline champion/challenger experiment on synthetic data."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import inspect
import json
import math
from pathlib import Path
from statistics import NormalDist
from unittest.mock import patch

import numpy as np
import pandas as pd
import sklearn
import xgboost as xgb
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

if __package__:
    from .evaluation import ALPHA, BOOTSTRAPS, PRACTICAL_MARGIN, THRESHOLD, decide, paired_evaluate
else:
    from evaluation import ALPHA, BOOTSTRAPS, PRACTICAL_MARGIN, THRESHOLD, decide, paired_evaluate

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "services/data_simulator/simulator.py"
FEATURES = ["age", "income", "loan_amount", "credit_score", "employment_years", "debt_to_income"]
SEED = 20261229
OLD_N, EXTRA_CLEAN_N, NEW_DRIFT_N, HOLDOUT_N = 500, 200, 2000, 5000
ASSUMED_PAIRED_LOSS_SD = 0.15
TARGET_POWER = 0.80
MODEL_PARAMS = dict(n_estimators=300, max_depth=5, learning_rate=0.05,
                    subsample=0.8, colsample_bytree=0.8,
                    eval_metric="logloss", random_state=42, n_jobs=1,
                    tree_method="hist")


def load_generator():
    """Use the service's exact generator, without invoking main or opening connections."""
    dummy = {"POSTGRES_HOST": "unused", "POSTGRES_PORT": "5432", "POSTGRES_DB": "unused",
             "POSTGRES_USER": "unused", "POSTGRES_PASSWORD": "unused",
             "REDIS_HOST": "unused", "REDIS_PORT": "6379"}
    spec = importlib.util.spec_from_file_location("offline_loan_simulator", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    with patch.dict("os.environ", dummy):
        spec.loader.exec_module(module)
    return module.generate_row


def sample(generate, n, drift, seed):
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame([generate(drift=drift, rng=rng) for _ in range(n)])
    if not (frame["drift_injected"].eq(drift).all()):
        raise ValueError("Unexpected simulator drift flag")
    X = frame[FEATURES].to_numpy(dtype=np.float64)
    y = frame["default_label"].to_numpy(dtype=np.int8)
    if not np.isfinite(X).all() or not np.isin(y, [0, 1]).all():
        raise ValueError("Simulator generated invalid data")
    return X, y


def data_info(X, y):
    digest = hashlib.sha256(X.astype("<f8").tobytes() + y.astype("i1").tobytes()).hexdigest()
    return {"rows": len(y), "defaults": int(y.sum()), "default_rate": float(y.mean()),
            "sha256": digest}


def new_pipeline():
    # Freeze initial trainer's unweighted recipe to isolate the data update.
    return Pipeline([("scaler", StandardScaler()), ("clf", xgb.XGBClassifier(**MODEL_PARAMS))])


def design_power(n=HOLDOUT_N, paired_sd=ASSUMED_PAIRED_LOSS_SD):
    z = NormalDist().inv_cdf(1 - ALPHA / 2) + NormalDist().inv_cdf(TARGET_POWER)
    mde = z * paired_sd / math.sqrt(n)
    return {"assumed_sd_paired_brier_loss_difference": paired_sd,
            "n_pairs": n, "alpha_two_sided": ALPHA, "target_power": TARGET_POWER,
            "mde_above_zero": mde, "true_improvement_for_80pct_power_above_margin": PRACTICAL_MARGIN + mde,
            "assumption_sensitivity_mde": {str(sd): z * sd / math.sqrt(n) for sd in (0.10, 0.15, 0.20)}}


def run():
    generate = load_generator()
    child_seeds = np.random.SeedSequence(SEED).spawn(7)
    old = sample(generate, OLD_N, False, child_seeds[0])
    pre_drift = sample(generate, EXTRA_CLEAN_N, False, child_seeds[1])
    added_drift = sample(generate, NEW_DRIFT_N, True, child_seeds[2])
    clean_test = sample(generate, HOLDOUT_N, False, child_seeds[3])
    drift_test = sample(generate, HOLDOUT_N, True, child_seeds[4])
    data_sets = (old, pre_drift, added_drift, clean_test, drift_test)
    row_keys = [set(map(tuple, X)) for X, _ in data_sets]
    if any(row_keys[i] & row_keys[j] for i in range(len(row_keys)) for j in range(i)):
        raise ValueError("Training/holdout data overlap")
    expanded = (np.concatenate([d[0] for d in data_sets[:3]]), np.concatenate([d[1] for d in data_sets[:3]]))
    champion, challenger = new_pipeline(), new_pipeline()
    champion.fit(*old)
    challenger.fit(*expanded)
    scores = {}
    for key, data, child_seed in (("clean", clean_test, child_seeds[5]), ("drift", drift_test, child_seeds[6])):
        X, y = data
        old_p, new_p = champion.predict_proba(X)[:, 1], challenger.predict_proba(X)[:, 1]
        scores[key] = paired_evaluate(y, old_p, new_p, np.random.default_rng(child_seed))
    return {
        "design": {"seed": SEED, "bootstrap_pairs_replicates": BOOTSTRAPS, "threshold": THRESHOLD,
                   "generator_function_sha256": hashlib.sha256(inspect.getsource(generate).encode("utf-8")).hexdigest(),
                   "features": FEATURES, "model_params_both": MODEL_PARAMS,
                   "primary_metric": "drift Brier loss old minus new",
                   "power_sensitivity": design_power(),
                   "data": {key: data_info(*val) for key, val in {
                       "old_train": old, "added_clean": pre_drift, "added_drift": added_drift,
                       "new_train": expanded, "clean_holdout": clean_test, "drift_holdout": drift_test}.items()},
                   "versions": {"numpy": np.__version__, "pandas": pd.__version__,
                                "sklearn": sklearn.__version__, "xgboost": xgb.__version__}},
        "metrics": scores, "decision": decide(scores["clean"], scores["drift"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "experiments/results.json")
    args = parser.parse_args()
    result = run()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n")
    for segment, results in result["metrics"].items():
        print(f"{segment}: ")
        for name, m in results.items():
            print(f"  {name:30s} old={m['old']:.4f} new={m['new']:.4f} improvement={m['improvement']:+.4f}"
                  f" 95% CI [{m['ci95_lower']:+.4f}, {m['ci95_upper']:+.4f}]")
    print(json.dumps(result["decision"], indent=2))
    print(f"Saved {args.output}")


if __name__ == "__main__":
    main()
