# Offline champion/challenger: paired experiment under drift

**Scope:** synthetic loan-default simulation, local only. No actual loans, customers, business outcomes, traffic assignment, serving/registry mutation, or deployment. This evaluates two offline model snapshots trained with the platform's simulator, not a live A/B test. Results are conditional on this particular simulator, training samples and learning algorithm.

## Predeclared protocol

1. Use `services/data_simulator/simulator.py::generate_row` directly, with independent `SeedSequence` child streams derived from fixed seed 20261229. The simulator changes income and credit score distributions and adds 0.12 to default probability under drift. Both feature and outcome mechanisms shift.
2. Old model: 500 clean rows (original service seed default). Challenger: those same 500 rows, 200 additional clean rows (original pre-drift default), and 2,000 post-drift rows. Both fit the same unweighted StandardScaler + XGBoost initial-trainer recipe; freeze hyperparameters and single-threaded execution. Fit all assigned training rows; no tuning on evaluation data. The intervention is adding more recent data; changing sample size and distribution together cannot identify their separate contributions.
3. Two independent held-out cohorts, 5,000 clean and 5,000 drifted rows. No training/evaluation overlap. Same labeled rows for both models within each cohort. This paired comparison controls case mix and is more statistically efficient than routing half the synthetic cases to each model. Real routing and delayed labels are outside scope.
4. Primary endpoint: drift Brier loss improvement (old minus new). Require its 95% CI lower bound to exceed **0.005 absolute**. Percentile intervals from 1,000 paired bootstrap resamples quantify holdout sampling variability for fixed fitted models, not training/model selection uncertainty. All deltas positive = better.
5. Additional predeclared gates require the 95% lower bound to exceed -0.01 for clean Brier improvement, -0.02 for drift ROC-AUC improvement, -0.05 for drift recall improvement, and -0.10 for drift FPR reduction. Recall/FPR use the existing platform's 0.15 cutoff (not a lending recommendation). Fail any gate → hold. These margins are demonstrative, not derived from customer costs or regulation.
6. Planning sensitivity: for 5,000 pairs, two-sided 95% normal approximation and 80% target power, assuming paired Brier loss-difference SD=0.15, detectable improvement against zero is ~0.00594. Clearing the .005 practical margin with 80% power needs true improvement ~0.01094. Assumed SDs 0.10 and 0.20 give MDEs ~0.00396 and ~0.00792. Assumptions declared before running, not realized power or guarantees. No seeds or thresholds adjusted after evaluation.

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r experiments/requirements.txt
python experiments/run.py
python -m pytest -q experiments
```

Run from repository root. No Docker, MLflow server, PostgreSQL, Redis, external service or network is needed during execution. Installation uses public PyPI packages. The synthetic service module is imported without running its service or connecting anywhere. Replay with `--output /tmp/model-comparison.json` and compare JSON (identical in tested environment).

## Measured decision (fixed run)

Full result, gates, parameters, seeds, class counts and versions in [`results.json`](results.json). Clean holdout 269/5,000 default labels (5.38%); drift holdout 903/5,000 (18.06%); old training 24/500 and challenger training 475/2,700. These are synthetic labels, not observed lending outcomes.

| Gate | Old | New | Improvement (95% paired CI) | Required lower bound | Result |
|---|---:|---:|---:|---:|---|
| Drift Brier loss | 0.1721 | 0.1599 | +0.0121 [0.0081, 0.0157] | >0.005 | Pass |
| Clean Brier loss | 0.0551 | 0.0633 | −0.0082 [−0.0104, −0.0060] | >−0.010 | Fail |
| Drift ROC-AUC | 0.5239 | 0.5111 | −0.0128 [−0.0400, 0.0130] | >−0.020 | Fail |
| Drift recall @0.15 | 6.31% | 47.95% | +41.64 pp [+38.19, +45.18] | >−5 pp | Pass |
| Drift FPR @0.15 | 5.86% | 46.86% | −41.01 pp [−42.58, −39.40] | >−10 pp | Fail |

**Decision: hold the old model.** The challenger met the primary probabilistic-scoring margin and improved recall, but flagged far more synthetic non-defaults at the fixed cutoff and failed clean-data and drift ranking noninferiority. Better Brier score alone does not establish acceptable decisions. The incumbent itself is weak (AUC near 0.5); a hold is a refusal to promote this candidate, not endorsement for lending use.

## Continual multiobjective selection contract

`evaluation.rank_eligible_candidates` evaluates a bounded set of candidates on **selection-only** clean/drift data against a common incumbent using the same paired gate. Exclude any failing candidate; rank eligible options by highest drift Brier improvement, then drift ROC-AUC improvement, then stable candidate ID. No eligible candidate → retain incumbent without examining confirmation data. Evaluate only the selected candidate once on an untouched, disjoint confirmation cohort with the same gate; do not try runner-ups on those confirmation data. Persist the selection and confirmation results separately. Insufficient cohorts (<100 total or <20 per class) are a hold, not a pass. Retain the fixed run above as an independent one-candidate baseline; its already-viewed holdout is not used for new model selection or confirmation. Known synthetic prediction arrays test rejection and ranking. Service integration can use larger seed/split sizes and fresh reserved drift cohorts, so actual sample size and CIs may differ from this fixed run.

## Limitations

- Stylized synthetic risk model/shift with complete labels; unsuitable for actual credit decisions. No live randomized A/B, uplift, customer benefit, fairness, cost model or production reliability claim.
- Fixed training pair; CIs conditional on fits. Stronger generalization study would repeat independently generated training cohorts with a predeclared analysis.
- Shared pure evaluation gate does not mutate any registry; the fixed offline run never deploys or promotes a model.
