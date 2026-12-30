# Local MLOps Platform

A complete, self-contained model lifecycle system that runs with a single command.

```
docker compose up --build
```

No cloud account required. Docker Compose v2.17+ and BuildKit are required. Published ports bind to loopback; no external Traefik network is needed. This synthetic educational demo is not a production credit decision system. **Known vulnerabilities remain, including a critical PostgreSQL-image helper finding. The [time-limited security baseline](docs/security-scanning.md#temporary-local-demo-baseline) accepts exact existing findings until 2027-01-29 UTC; a green policy check is not a clean scan. Local synthetic use only: do not deploy in cloud or expose publicly.**

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│  Data Layer                                                      │
│  PostgreSQL (feature store + logs) ◄── data_simulator           │
│  Redis (online feature cache)                                    │
└────────────────────┬────────────────────────────────────────────┘
                     │
┌────────────────────▼────────────────────────────────────────────┐
│  Training Layer                                                  │
│  training service ──► MLflow (tracking + registry)              │
└────────────────────┬────────────────────────────────────────────┘
                     │ champion model
┌────────────────────▼────────────────────────────────────────────┐
│  Serving Layer                                                   │
│  FastAPI /predict  /health  /metrics  /reload                   │
└────────────────────┬────────────────────────────────────────────┘
          Prometheus │ scrapes /metrics
┌────────────────────▼────────────────────────────────────────────┐
│  Monitoring Layer                                                │
│  Evidently drift reports ──► retraining trigger                 │
│  Prometheus + Grafana dashboards                                │
└─────────────────────────────────────────────────────────────────┘
```

## Service Map

| Service          | URL / Port              | Description                            |
|------------------|-------------------------|----------------------------------------|
| MLflow UI        | http://localhost:5000   | Experiment tracking + model registry   |
| Serving API      | http://localhost:8000   | FastAPI prediction endpoint            |
| Retraining API   | http://localhost:8001   | Manual + auto retraining trigger       |
| Prometheus       | http://localhost:9090   | Metrics store                          |
| Grafana          | http://localhost:3000   | Live dashboard (admin / mlops)         |
| PostgreSQL       | internal postgres:5432          | Feature store + prediction log         |
| Redis            | internal redis:6379          | Online feature cache                   |

## One-command verified demo

```bash
bash scripts/demo.sh
```

The isolated synthetic demo starts the real Compose services, waits for the autonomous challenger cycle and reports why the champion was retained or promoted. It leaves the dashboards and registry running for inspection, pauses the simulator/monitor after the decision, and never automatically deletes existing volumes. See the [demo walkthrough, real Compose evidence and dashboard screenshot artifact](docs/demo.md). The [portable AWS/Azure/GCP infrastructure](infra/README.md) is optional Terraform/OpenTofu source; it has not been provisioned and the local demo needs no cloud resources.

## Quick Start

```bash
# 1. Start everything
cd mlops-platform
docker compose up --build

# 2. Wait ~3-5 minutes for:
#    - Postgres to seed 3,000 clean synthetic rows
#    - MLflow to become healthy
#    - Training service to run and register the first model
#    - Serving service to load the champion model

# 3. Check the serving API is ready
curl http://localhost:8000/health

# 4. Make a prediction
curl -s -X POST http://localhost:8000/predict \
  -H "Content-Type: application/json" \
  -d '{
    "age": 35,
    "income": 65000,
    "loan_amount": 12000,
    "credit_score": 710,
    "employment_years": 8,
    "debt_to_income": 0.28
  }' | python -m json.tool
```

---

## Demo Walkthrough: Observing Drift

### Step 1 — Baseline

After startup, open:
- **Grafana** → http://localhost:3000 (admin/mlops) → MLOps folder → "Loan Model Health"
- **MLflow** → http://localhost:5000 → `loan_default` experiment

The displayed default rate is predicted at the serving threshold, not observed labels. Synthetic clean labels average about 5%.

### Step 2 — Watch drift inject automatically

The `data_simulator` service injects covariate shift after it has produced 200 rows
post-seed. Income drops from mean ~$60k to ~$42k and credit_score from 680 to 640.

You can watch the row count:
```bash
docker compose exec postgres psql -U mlops -d mlops \
  -c "SELECT drift_injected, COUNT(*) FROM loan_features GROUP BY drift_injected;"
```

### Step 3 — Monitor drift detection

The `monitoring` service runs an Evidently drift check every 2 minutes.
Watch the logs:
```bash
docker compose logs -f monitoring
```

When drift is detected (share_of_drifted_columns ≥ 0.15), you'll see:
```
DRIFT DETECTED (score=0.33 >= threshold=0.15). Triggering retraining …
```

### Step 4 — Watch retraining

```bash
# See retraining logs
docker compose logs -f retraining

# Check retrain status via API
curl http://localhost:8001/status | python -m json.tool
```

### Step 5 — Confirm model promotion

In MLflow UI → Models → `loan_default_model`, you'll see a new version
with a candidate-status tag after each completed trial. Only the best guardrail-eligible validation challenger can advance after passing independent confirmation. A rejection keeps the champion.

In Grafana, the **Current Model Version** panel increments only after promotion and serving reload.

### Step 6 — Manual trigger

You can force a drift check + retrain at any time:
```bash
# Force retraining
curl -X POST http://localhost:8001/retrain

# Hot-reload the serving model
curl -X POST http://localhost:8000/reload
```

---

## Generate Load for Realistic Metrics

Run this in a terminal to send 200 predictions:

```bash
for i in $(seq 1 200); do
  curl -s -X POST http://localhost:8000/predict \
    -H "Content-Type: application/json" \
    -d "{
      \"age\": $((RANDOM % 50 + 20)),
      \"income\": $((RANDOM % 80000 + 20000)),
      \"loan_amount\": $((RANDOM % 30000 + 5000)),
      \"credit_score\": $((RANDOM % 300 + 550)),
      \"employment_years\": $((RANDOM % 15 + 1)),
      \"debt_to_income\": 0.$((RANDOM % 60 + 10))
    }" > /dev/null
  sleep 0.1
done
echo "Done"
```

Watch the Grafana dashboard update in real time.

---

## Prometheus Metrics

The `/metrics` endpoint exposes:

| Metric | Type | Description |
|---|---|---|
| `loan_prediction_requests_total` | Counter | Total requests by status |
| `loan_prediction_latency_seconds` | Histogram | Inference latency |
| `loan_default_probability` | Histogram | Distribution of predicted probabilities |
| `loan_predicted_default_rate` | Gauge | Rolling default rate (last 100 requests) |
| `loan_model_version` | Gauge | Currently loaded model version number |

---

## Automatic bounded challenger search
At each drift trigger (or manual retrain), generate three fixed XGBoost recipes: original weighted, unweighted, and shallow regularized. Fit on ID modulo 5 remainders 2–4 (60%); remainder 1 is reserved for selection (20%), remainder 0 for independent confirmation (20%). Neither holdout is ever used to fit any model. The two clean cohorts are frozen at the initial champion cutoff; new drift cohorts contain only heldout IDs newer than the previous completed comparison. Both selection and confirmation require 100 rows and 20 positives and negatives per cohort. Wait for more labels rather than relaxing the guardrails. The synthetic 3,000-row clean seed gives 600 rows per clean holdout and a 0.25s stream allows drift rows to accumulate in minutes.

Each trial uses the identical heldout rows for champion and challenger, with paired bootstrap 95% intervals. Selection uses drift Brier improvement (primary), then ROC-AUC improvement, then recipe name; every predeclared clean Brier, drift Brier, AUC, recall and FPR gate must first pass. Only the single eligible finalist sees confirmation. No winner or failed confirmation retains champion. Completed cycles consume their drift batch even when rejected; underpowered checks do not. MLflow records each nested trial, metrics, decision, and cycle JSON. Freshness limits repeated data reuse; frozen clean cohorts are still reused and sequential testing remains a limitation. Do not use this demo for real credit decisions.

## Local integration tests without Docker
Activate a Python 3.12 virtual environment and run:

```bash
python -m pip install -r services/serving/requirements.txt -r services/monitoring/requirements.txt -r services/retraining/requirements.txt "setuptools==84.1.0" "sqlalchemy==2.1.10" httpx pytest
python -m pytest -q -s tests/test_local_lifecycle.py experiments/test_run.py tests/test_security_gate.py
```

Tests use actual local SQLite MLflow, XGBoost, Evidently and FastAPI ASGI routes. Postgres reads/logging and HTTP transport are replaced with synthetic fixtures; no Docker, Redis, or monitoring dashboard verification is implied.

## Recorded local test result
The [synthetic local lifecycle result](docs/local-lifecycle-result.json) recorded 100/100 valid ASGI requests (median 3.67 ms, p95 5.54 ms, sequential in-process and mocked DB), detected 2/6 drifted features (0.333 at a configured threshold of 0.15), and registered three challenger versions in Staging. The shallow regularized recipe led drift validation Brier improvement by 0.0228 (paired 95% CI 0.0125 to 0.0325) but failed the AUC and false-positive guardrails. No challenger passed every validation guardrail, so confirmation was not scored and version 1 remained Production. A repeat trigger with no fresh drift correctly held and registered no additional model. Timings are environment-specific, not production service or load-test guarantees.

## Shutting Down

```bash
docker compose down          # stop containers, keep volumes
docker compose down -v       # stop + wipe all data (full reset)
```

For existing MLflow 2 local databases, see the [explicit registry upgrade guide](docs/registry-migration.md) before starting the upgraded stack. The old measured demo evidence above is historical; the runtime now uses a single champion alias.
Existing data volumes also require the [upstream image migration guide](docs/upstream-upgrades.md).
