#!/usr/bin/env bash
# One-shot, local synthetic model-lifecycle demonstration. No cloud resources.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# Reject accidental targeting of any other existing Compose project.
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-mlops-demo}"
case "$COMPOSE_PROJECT_NAME" in
  mlops-demo|mlops-smoke) ;;
  *) echo "Refusing unexpected Compose project: $COMPOSE_PROJECT_NAME" >&2; exit 2;;
esac
export COMPOSE_FILE="docker-compose.yml:tests/compose.smoke.yml"
export MLOPS_DEMO_REPORT="${MLOPS_DEMO_REPORT:-demo-output/decision.json}"
case "${1:-up}" in
  up)
    docker compose config --quiet
    if [[ -n "$(docker compose ps -a -q)" ]]; then
      echo "Demo stack already exists. Use 'bash scripts/demo.sh down' to explicitly remove its containers/volumes, or 'bash scripts/demo.sh resume' to continue." >&2
      exit 1
    fi
    echo "Starting isolated synthetic demo; image builds may take several minutes."
    docker compose up --build -d
    python3 tests/compose_smoke.py
    echo "Evidence: $MLOPS_DEMO_REPORT"
    echo "Open Grafana: http://127.0.0.1:3000/d/mlops-model-health/model-health"
    echo "Open MLflow:  http://127.0.0.1:5000"
    echo "Status:      http://127.0.0.1:8001/status"
    echo "Simulator and monitor paused after the decision. Resume with: bash scripts/demo.sh resume"
    echo "Explicitly clean up the disposable demo data: bash scripts/demo.sh down"
    ;;
  resume)
    docker compose start data_simulator monitoring
    ;;
  down)
    docker compose down -v --remove-orphans
    ;;
  *)
    echo "Usage: bash scripts/demo.sh [up|resume|down]" >&2; exit 2;;
esac
