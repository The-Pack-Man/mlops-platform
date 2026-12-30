import numpy as np
import pytest

from experiments.run import decide, design_power, load_generator, paired_evaluate, sample
from experiments.evaluation import rank_eligible_candidates


def test_independent_seeded_generator_and_feature_shape():
    generate = load_generator()
    a, b = np.random.SeedSequence(123).spawn(2)
    X1, y1 = sample(generate, 100, False, a)
    X2, y2 = sample(generate, 100, True, b)
    X1_repeat, y1_repeat = sample(generate, 100, False, a)
    assert X1.shape == X2.shape == (100, 6)
    np.testing.assert_array_equal(X1, X1_repeat)
    np.testing.assert_array_equal(y1, y1_repeat)
    assert not set(map(tuple, X1)) & set(map(tuple, X2))


def test_paired_identical_predictions_zero_delta_and_ci():
    y = np.tile([0, 1], 100)
    p = np.tile([0.25, 0.75], 100)
    result = paired_evaluate(y, p, p, np.random.default_rng(100), repeats=20)
    for metric in result.values():
        assert metric["improvement"] == metric["ci95_lower"] == metric["ci95_upper"] == 0
    assert decide(result, result)["recommendation"] == "hold_old_model"


def test_guardrails_reject_even_when_primary_passes():
    good = {"brier": {"ci95_lower": 0.01}, "roc_auc": {"ci95_lower": 0.01},
            "recall_at_0.15": {"ci95_lower": 0.01}, "false_positive_rate_at_0.15": {"ci95_lower": 0.01}}
    assert decide(good, good)["recommendation"] == "candidate_eligible_for_next_review"
    bad = {**good, "false_positive_rate_at_0.15": {"ci95_lower": -0.13}}
    decision = decide(good, bad)
    assert decision["gates"]["drift_brier_superiority"]["pass"]
    assert not decision["gates"]["drift_fpr_noninferiority"]["pass"]
    assert decision["recommendation"] == "hold_old_model"
    assert not decision["registry_changed"]


def test_invalid_prediction_fails_and_power_increases_with_n():
    with pytest.raises(ValueError):
        paired_evaluate(np.array([0, 1]), np.array([0.2, np.nan]), np.array([0.1, 0.8]), np.random.default_rng(1))
    assert design_power(10_000)["mde_above_zero"] < design_power(5_000)["mde_above_zero"]


def test_gate_from_known_synthetic_probability_arrays():
    y = np.tile([0, 1], 100)
    old = np.where(y == 1, 0.16, 0.01)
    new_good = np.where(y == 1, 0.90, 0.05)
    new_bad_fpr = np.where(y == 1, 0.90, 0.30)
    clean = paired_evaluate(y, old, old, np.random.default_rng(1), repeats=50)
    improved = paired_evaluate(y, old, new_good, np.random.default_rng(2), repeats=50)
    unsafe = paired_evaluate(y, old, new_bad_fpr, np.random.default_rng(3), repeats=50)
    assert decide(clean, improved)["recommendation"] == "candidate_eligible_for_next_review"
    rejection = decide(clean, unsafe)
    assert rejection["gates"]["drift_brier_superiority"]["pass"]
    assert not rejection["gates"]["drift_fpr_noninferiority"]["pass"]
    assert rejection["recommendation"] == "hold_old_model"


def test_insufficient_cohort_class_counts_rejected():
    y = np.array([0] * 90 + [1] * 10)
    p = np.full(100, 0.1)
    with pytest.raises(ValueError, match="Not enough held-out labels"):
        paired_evaluate(y, p, p, np.random.default_rng(1))


def test_multiobjective_ranking_selects_only_eligible_candidates():
    y = np.tile([0, 1], 100)
    old = np.where(y == 1, 0.16, 0.01)
    clean = paired_evaluate(y, old, old, np.random.default_rng(6), repeats=40)
    stronger = paired_evaluate(y, old, np.where(y == 1, 0.75, 0.05), np.random.default_rng(7), repeats=40)
    weaker = paired_evaluate(y, old, np.where(y == 1, 0.60, 0.10), np.random.default_rng(8), repeats=40)
    unsafe = paired_evaluate(y, old, np.where(y == 1, 1.0, 0.16), np.random.default_rng(9), repeats=40)
    assert unsafe["brier"]["improvement"] > stronger["brier"]["improvement"]
    options = {"weak": {"clean": clean, "drift": weaker},
               "strong": {"clean": clean, "drift": stronger},
               "unsafe": {"clean": clean, "drift": unsafe}}
    result = rank_eligible_candidates(options)
    assert result["ranking"] == ["strong", "weak"]
    assert result["selected"] == "strong"
    assert not result["decisions"]["unsafe"]["gates"]["drift_fpr_noninferiority"]["pass"]
    assert rank_eligible_candidates({"unsafe": options["unsafe"]})["selected"] is None
    assert rank_eligible_candidates({})["selected"] is None


def test_multiobjective_ties_rank_auc_then_id():
    def metric(brier, auc):
        return {"brier": {"ci95_lower": 0.02, "improvement": brier},
                "roc_auc": {"ci95_lower": 0.01, "improvement": auc},
                "recall_at_0.15": {"ci95_lower": 0.01},
                "false_positive_rate_at_0.15": {"ci95_lower": 0.01}}
    candidates = {name: {"clean": metric(0.02, 0.01), "drift": metric(0.02, auc)}
                  for name, auc in [("z-tie", 0.04), ("low-auc", 0.01), ("a-tie", 0.04)]}
    assert rank_eligible_candidates(candidates)["ranking"] == ["a-tie", "z-tie", "low-auc"]
