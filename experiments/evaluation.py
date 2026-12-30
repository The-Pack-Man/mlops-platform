"""Pure paired evaluation and predeclared gate, shared by offline and service paths."""
from __future__ import annotations

import numpy as np
from sklearn.metrics import roc_auc_score

BOOTSTRAPS = 1000
THRESHOLD = 0.15
PRACTICAL_MARGIN = 0.005
CLEAN_BRIER_TOLERANCE = 0.01
DRIFT_AUC_TOLERANCE = 0.02
DRIFT_RECALL_TOLERANCE = 0.05
DRIFT_FPR_TOLERANCE = 0.10
ALPHA = 0.05
MIN_COHORT_ROWS = 100
MIN_CLASS_ROWS = 20


def metrics(y, p):
    label = p >= THRESHOLD
    positive = y == 1
    negative = ~positive
    if not positive.any() or not negative.any():
        raise ValueError("Both classes required for evaluation")
    return np.array([np.mean((p - y) ** 2), roc_auc_score(y, p),
                     np.mean(label[positive]), np.mean(label[negative])], dtype=float)


METRIC_NAMES = ("brier", "roc_auc", "recall_at_0.15", "false_positive_rate_at_0.15")
# All deltas oriented so positive means candidate better; FPR goes down.
SIGN = np.array([-1, 1, 1, -1])


def paired_evaluate(y, old_p, new_p, rng, repeats=BOOTSTRAPS):
    y = np.asarray(y)
    old_p, new_p = np.asarray(old_p), np.asarray(new_p)
    if y.ndim != 1 or old_p.shape != y.shape or new_p.shape != y.shape:
        raise ValueError("Paired observations must align")
    if not np.isin(y, [0, 1]).all():
        raise ValueError("Labels must be binary")
    if len(y) < MIN_COHORT_ROWS or min(int(y.sum()), int((y == 0).sum())) < MIN_CLASS_ROWS:
        raise ValueError(f"Not enough held-out labels: need >= {MIN_COHORT_ROWS} rows and >= {MIN_CLASS_ROWS} per class")
    if repeats < 2:
        raise ValueError("At least two bootstrap replicates required")
    for p in (old_p, new_p):
        if not np.isfinite(p).all() or not ((0 <= p) & (p <= 1)).all():
            raise ValueError("Non-finite or out-of-range predicted probability")
    old_m, new_m = metrics(y, old_p), metrics(y, new_p)
    deltas = (new_m - old_m) * SIGN
    draws = np.empty((repeats, len(METRIC_NAMES)))
    for i in range(repeats):
        # Same independently sampled row indices for both arms (paired). No resampling
        # of training data; this measures holdout sampling uncertainty, conditional on fit.
        idx = rng.integers(0, len(y), size=len(y))
        draws[i] = (metrics(y[idx], new_p[idx]) - metrics(y[idx], old_p[idx])) * SIGN
    lower, upper = np.quantile(draws, [ALPHA / 2, 1 - ALPHA / 2], axis=0)
    return {name: {"old": float(old_m[i]), "new": float(new_m[i]),
                   "improvement": float(deltas[i]),
                   "ci95_lower": float(lower[i]), "ci95_upper": float(upper[i])}
            for i, name in enumerate(METRIC_NAMES)}


def decide(clean, drift):
    # Conservative decision: every lower confidence bound must clear its predeclared margin.
    specs = [
        ("drift_brier_superiority", drift, "brier", PRACTICAL_MARGIN),
        ("clean_brier_noninferiority", clean, "brier", -CLEAN_BRIER_TOLERANCE),
        ("drift_auc_noninferiority", drift, "roc_auc", -DRIFT_AUC_TOLERANCE),
        ("drift_recall_noninferiority", drift, "recall_at_0.15", -DRIFT_RECALL_TOLERANCE),
        ("drift_fpr_noninferiority", drift, "false_positive_rate_at_0.15", -DRIFT_FPR_TOLERANCE),
    ]
    gates = {name: {"lower_bound": table[metric]["ci95_lower"], "required_lower_bound": margin,
                    "pass": bool(table[metric]["ci95_lower"] > margin)}
             for name, table, metric, margin in specs}
    return {"recommendation": "candidate_eligible_for_next_review" if all(x["pass"] for x in gates.values()) else "hold_old_model",
            "gates": gates, "registry_changed": False}


def rank_eligible_candidates(candidates):
    """Rank only candidates that pass every gate on selection data.

    The caller must evaluate the selected candidate once on separate confirmation
    data; no confirmation labels are used by this function. Metric deltas are
    oriented positive = better. The deterministic final tie-break is candidate ID.
    """
    decisions = {name: decide(cohorts["clean"], cohorts["drift"])
                 for name, cohorts in sorted(candidates.items())}
    eligible = [name for name, verdict in decisions.items()
                if verdict["recommendation"] == "candidate_eligible_for_next_review"]
    ranking = sorted(eligible, key=lambda name: (
        -candidates[name]["drift"]["brier"]["improvement"],
        -candidates[name]["drift"]["roc_auc"]["improvement"],
        name,
    ))
    return {"selected": ranking[0] if ranking else None, "ranking": ranking,
            "decisions": decisions}
