# One-command local model lifecycle demo

Requires Docker Desktop/Engine with Docker Compose v2.17+, BuildKit, Bash,
and Python 3 on the host. On Windows, run from Git Bash or WSL with Docker
integration. No cloud account, cloud deployment, or real customer data is used.
The first image build can take several minutes. After startup, the script gives
the autonomous monitor up to eight minutes to observe sufficient drift data and
finish a challenger search.

```bash
bash scripts/demo.sh
```

This starts the actual Postgres, Redis, MLflow, FastAPI serving/retraining,
Evidently monitoring, Prometheus and Grafana services on loopback, in a separate
Compose project named `mlops-demo`. An override accelerates synthetic generation
(25 ms between rows, one-minute monitoring and cooldown), without changing the
data distribution, candidate recipes, confidence intervals or thresholds. The
script makes real API requests, checks persistent database/Redis activity, waits
for the monitor to trigger retraining without a manual POST, prints each
candidate's Brier improvement/CI and failed gates, and writes the full exact
decision to `demo-output/decision.json`.

After the decision, simulator and monitoring pause, while API, registry and
dashboard remain available for inspection. The demo does not delete existing data
or force a healthy-looking result. If an existing demo is detected, the script
stops rather than automatically destroying its volumes. Run these commands as
appropriate:

```bash
# Continue automated drift/challenger cycles after inspection:
bash scripts/demo.sh resume

# Explicitly delete ONLY this disposable Compose project's volumes:
bash scripts/demo.sh down
```

View the real local [Grafana dashboard](http://127.0.0.1:3000/d/mlops-model-health/model-health)
(demo login admin / mlops), [MLflow registry](http://127.0.0.1:5000) and
[retraining decision](http://127.0.0.1:8001/status). A normal launch with
`docker compose up --build` retains the default slower continuously running
simulator and monitor rather than pausing at a result.

## What the real Compose smoke observed

[GitHub Actions run 52664428646](https://github.com/The-Pack-Man/mlops-platform/actions/runs/52664428646)
built and started all services and completed the actual autonomous lifecycle,
using synthetic data and the accelerated timing only. 550 drifted rows
(99 positive) entered candidate selection, 550 drifted rows (107 positive)
were reserved for confirmation, and 640 clean rows were reserved for each
partition. All three recipes registered in Staging. The shallow regularized
challenger reduced Brier loss from 0.167627 to 0.152101, an improvement of
0.015527 (paired 95% CI 0.008185 to 0.023122). However, its drifted AUC lower
confidence bound failed noninferiority and its false-positive rate increased
from 4.88% to 29.27% at the same 0.15 scoring threshold. Neither other candidate
passed all selection gates either. No confirmation data was scored, and
Production model version 1 continued serving. A HOLD is an expected and
successful outcome when the evidence does not justify promotion.

The [Docker Compose smoke workflow](https://github.com/The-Pack-Man/mlops-platform/actions/workflows/compose-smoke.yml)
archives `compose-smoke-diagnostics` with real service logs, decision evidence,
and a screenshot captured from the running Grafana dashboard (not a simulated
mockup). Download the artifact from a completed run. The measurements are
synthetic portfolio evidence, not production performance; the default stack
is not a hardened credit decision service. Dataset timing means exact cohort
sizes and metrics can vary between real-time Compose runs. The clean guardrails
remain frozen, and selection and confirmation drift rows are separate.

## Preserved dashboard screenshot (real CI evidence)

The image below was captured directly from the running Grafana instance in
[GitHub Actions run 52670192934](https://github.com/The-Pack-Man/mlops-platform/actions/runs/52670192934)
at review commit `41cf827d42d9c6c2dede671867fa23bdc774a9e7`. It is preserved
here so it remains available after temporary CI artifacts expire. The
[original diagnostics artifact](https://github.com/The-Pack-Man/mlops-platform/actions/runs/52670192934/artifacts/18207796148)
contains the screenshot, decision JSON, logs and stack status.

![Real Grafana dashboard from the successful synthetic Compose demo](images/grafana-model-health.png)

This actual screen recorded 17 synthetic API requests, current model version
1, and a Prometheus histogram p99 of 4.95 ms. This is a single short demo
sample, not a production load or latency benchmark. The same run used 553
drifted selection records (100 positive) and 552 separate reserved
confirmation records (107 positive), alongside 640 fixed clean records in
each cohort. The shallow challenger reduced selection Brier loss from
0.168425 to 0.152566, a gain of 0.015859 (paired 95% CI 0.008562 to 0.023962),
but failed AUC and false-positive-rate guardrails. No candidate qualified for
independent confirmation; the old champion remained in Production. The
actual one-command demo and dashboard capture succeeded, and the CI runner
tore down the ephemeral stack.
