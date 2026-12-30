#!/usr/bin/env bash
# Integration test on an isolated, disposable Compose project. No user data.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

# A fresh, explicit project is mandatory: never operate on the default/demo stack.
project="mlops-upstream-upgrade-${GITHUB_RUN_ID:-$$}-${GITHUB_RUN_ATTEMPT:-1}"
old=(docker compose --project-name "$project" -f docker-compose.yml -f tests/compose.upgrade-old.yml)
new=(docker compose --project-name "$project" -f docker-compose.yml)
infra=(postgres redis prometheus grafana)
mkdir -p upgrade-logs
if [[ -n "$("${new[@]}" ps -a -q)" ]]; then
  echo "Refusing to touch pre-existing test project $project" >&2
  exit 1
fi
# Check for orphan volumes even if all containers have already been removed.
if [[ -n "$(docker volume ls -q --filter "label=com.docker.compose.project=$project")" ]]; then
  echo "Refusing to touch pre-existing volumes for $project" >&2
  exit 1
fi
cleanup() {
  local rc=$?
  trap - EXIT
  "${new[@]}" logs --no-color --timestamps > upgrade-logs/compose.log 2>&1 || true
  "${new[@]}" ps -a > upgrade-logs/status.txt || true
  "${new[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  exit "$rc"
}
trap cleanup EXIT
wait_for() {
  local label="$1"; shift
  local n
  for n in $(seq 1 90); do
    if "$@" >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  echo "Timed out waiting for $label" >&2
  return 1
}
pg_ready() { "${new[@]}" exec -T postgres pg_isready -U mlops -d mlops; }
redis_ready() { [[ "$("${new[@]}" exec -T redis redis-cli PING)" == 'PONG' ]]; }
prom_ready() { curl -fsS http://127.0.0.1:9090/-/ready; }
grafana_ready() { curl -fsS http://127.0.0.1:3000/api/health; }
wait_infra() {
  wait_for PostgreSQL pg_ready
  wait_for Redis redis_ready
  wait_for Prometheus prom_ready
  wait_for Grafana grafana_ready
}
pg_query() { "${new[@]}" exec -T postgres psql -U mlops -d mlops -qAt -v ON_ERROR_STOP=1 -c "$1"; }
# Grafana demo credentials are the existing Compose-local test defaults; never
# use or log credentials belonging to a user environment.
grafana_get() { curl -fsS -u admin:mlops "http://127.0.0.1:3000$1"; }
prom_query() { curl -fsSG http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=up{job="prometheus"}' "$@"; }

"${old[@]}" config --quiet
"${new[@]}" config --quiet
"${old[@]}" up --pull always -d "${infra[@]}"
wait_infra

# Prove there is meaningful, real persisted state in all four old volumes.
pg_query "CREATE TABLE upstream_upgrade_marker (marker text PRIMARY KEY); INSERT INTO upstream_upgrade_marker VALUES ('persisted-before-upgrade');"
[[ "$("${new[@]}" exec -T redis redis-cli SET upgrade-marker persisted-before-upgrade)" == "OK" ]]
[[ "$("${new[@]}" exec -T redis redis-cli SAVE)" == "OK" ]]
curl -fsS -u admin:mlops -H 'Content-Type: application/json' \
    -X POST http://127.0.0.1:3000/api/dashboards/db \
    --data '{"dashboard":{"id":null,"uid":"upgrade-persisted-marker","title":"Persisted migration marker","panels":[],"schemaVersion":39,"version":0},"overwrite":false}' \
    > upgrade-logs/grafana-created.json
grafana_get /api/dashboards/uid/upgrade-persisted-marker > upgrade-logs/grafana-before.json

# The old self-scrape must produce an actual sample; record its query time.
prom_has_sample() {
  prom_query | python3 -c 'import json, sys; j=json.load(sys.stdin); assert any(v["value"][1]=="1" for v in j["data"]["result"])'
}
wait_for 'old Prometheus self-scrape' prom_has_sample
prom_query > upgrade-logs/prom-before.json
old_time="$(python3 -c 'import json; j=json.load(open("upgrade-logs/prom-before.json")); print(next(v["value"][0] for v in j["data"]["result"] if v["value"][1]=="1"))')"
printf '%s\n' "$old_time" > upgrade-logs/old-sample-time.txt
pg_query 'SHOW server_version' > upgrade-logs/postgres-before.txt
"${new[@]}" exec -T redis redis-cli INFO server > upgrade-logs/redis-before.txt
curl -fsS http://127.0.0.1:9090/api/v1/status/buildinfo > upgrade-logs/prom-build-before.json
grafana_get /api/health > upgrade-logs/grafana-health-before.json

# Graceful stop only; no 'down -v', prune, or volume recreation before upgrade.
"${old[@]}" stop "${infra[@]}"
"${new[@]}" up --pull always --force-recreate -d "${infra[@]}"
wait_infra

[[ "$(pg_query 'SELECT marker FROM upstream_upgrade_marker')" == 'persisted-before-upgrade' ]]
[[ "$("${new[@]}" exec -T redis redis-cli GET upgrade-marker)" == 'persisted-before-upgrade' ]]
wait_for 'migrated Grafana dashboard' grafana_get /api/dashboards/uid/upgrade-persisted-marker
grafana_get /api/dashboards/uid/upgrade-persisted-marker > upgrade-logs/grafana-after.json
grafana_get /api/dashboards/uid/mlops-model-health > upgrade-logs/grafana-provisioned-after.json
python3 -c 'import json; j=json.load(open("upgrade-logs/grafana-after.json")); assert j["dashboard"]["uid"]=="upgrade-persisted-marker"; assert j["dashboard"]["title"]=="Persisted migration marker"'
# Query historical time, not a fresh sample emitted after the upgrade.
prom_query --data-urlencode "time=$old_time" > upgrade-logs/prom-after-historical.json
python3 -c 'import json; j=json.load(open("upgrade-logs/prom-after-historical.json")); assert any(v["value"][1]=="1" for v in j["data"]["result"])'
wait_for 'new Prometheus self-scrape' prom_has_sample
pg_query 'SHOW server_version' > upgrade-logs/postgres-after.txt
"${new[@]}" exec -T redis redis-cli INFO server > upgrade-logs/redis-after.txt
curl -fsS http://127.0.0.1:9090/api/v1/status/buildinfo > upgrade-logs/prom-build-after.json
grafana_get /api/health > upgrade-logs/grafana-health-after.json
python3 - <<'PYTEST'
import json
from pathlib import Path
p = Path("upgrade-logs")
assert (p/"postgres-after.txt").read_text().strip().startswith("15.20")
assert "redis_version:8.12.2" in (p/"redis-after.txt").read_text()
assert json.loads((p/"prom-build-after.json").read_text())["data"]["version"] == "3.13.7"
assert json.loads((p/"grafana-health-after.json").read_text())["version"] == "13.4.1"
print("All four persisted markers survived upgrade; exact target versions verified.")
PYTEST
printf '%s\n' "PostgreSQL row, Redis RDB key, Grafana dashboard and Prometheus historical sample persisted." > upgrade-logs/result.txt
