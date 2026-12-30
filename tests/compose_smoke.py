"""Black-box Compose smoke; no service stubs and no manual retrain request."""
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.request import Request, urlopen

SERVING = "http://127.0.0.1:8000"
RETRAIN = "http://127.0.0.1:8001"
MLFLOW = "http://127.0.0.1:5000"
PAYLOAD = {"age": 40, "income": 55000, "loan_amount": 14000,
           "credit_score": 680, "employment_years": 7, "debt_to_income": .3}


def request(url, data=None):
    body = None if data is None else json.dumps(data).encode()
    with urlopen(Request(url, data=body, headers={"Content-Type": "application/json"}),
                 timeout=15) as response:
        return json.load(response)


def wait_until(check, timeout, label):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except Exception as exc:
            last = repr(exc)
        time.sleep(3)
    raise RuntimeError(f"Timeout waiting for {label}; last exception: {last}")


def production():
    versions = request(MLFLOW + "/api/2.0/mlflow/registered-models/get-latest-versions",
                       {"name": "loan_default_model", "stages": ["Production"]})
    return versions["model_versions"][0]["version"]


def prediction():
    response = request(SERVING + "/predict", PAYLOAD)
    assert 0 <= response["default_probability"] <= 1
    return response


def completed_search():
    status = request(RETRAIN + "/status")
    if status["status"] == "failed":
        raise RuntimeError(status)
    result = status.get("result") or {}
    if status["status"] == "completed" and len(result.get("trials", {})) == 3:
        return result


def main():
    wait_until(lambda: request(SERVING + "/health")["model_loaded"], 120, "loaded model")
    wait_until(production, 60, "Production registry version")
    assert request(RETRAIN + "/health")["status"] == "ok"
    prediction()
    # Verify monitoring, database, and real HTTP retraining trigger: never POST
    # /retrain here. Insufficient fresh data may be held on an early interval.
    result = wait_until(completed_search, 480, "automatic three-candidate search")
    report_path = os.getenv("MLOPS_DEMO_REPORT")
    if report_path:
        path = Path(report_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2), flush=True)
    print("\nChallenger decision summary:")
    for name, trial in result["trials"].items():
        if "error" in trial:
            print(f"  {name}: ERROR {trial['error']}")
            continue
        metric = trial["selection"]["drift"]["brier"]
        failed = [k for k, g in trial["guardrails"]["gates"].items() if not g["pass"]]
        print(f"  {name}: drift Brier gain {metric['improvement']:+.4f}, "
              f"95% CI [{metric['ci95_lower']:+.4f}, {metric['ci95_upper']:+.4f}]; "
              f"failed gates: {', '.join(failed) or 'none'}")
    print("  Final decision:", result["decision"],
          "| champion promoted:", result["promoted"])
    assert all("error" not in trial for trial in result["trials"].values()), result
    assert result["cohorts"]["confirmation"]["drift"]["positive"] >= 20
    # Stop generators and further monitoring to freeze decision/registry checks.
    subprocess.run(["docker", "compose", "stop", "monitoring", "data_simulator"], check=True)
    expected = result["version"] if result["promoted"] else result["champion_version"]
    assert production() == expected
    assert prediction()["model_version"] == expected
    if result["promoted"]:
        assert result["serving_reloaded"]
    else:
        assert result["decision"] == "hold_old_model"
    redis_rows = subprocess.check_output(
        ["docker", "compose", "exec", "-T", "redis", "redis-cli", "LLEN", "feature_stream"],
        text=True,
    ).strip()
    assert int(redis_rows) > 0
    db_counts = subprocess.check_output(
        ["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "mlops", "-d", "mlops",
         "-At", "-c", "SELECT (SELECT COUNT(*) FROM prediction_log),"
         "(SELECT COUNT(*) FROM drift_reports)"],
        text=True,
    ).strip().split("|")
    assert all(int(count) > 0 for count in db_counts), db_counts
    # Give the real dashboard an observable short stream of requests. No load test.
    for _ in range(15):
        prediction()
        time.sleep(.5)
    # Monitoring stack readiness and actually published Prometheus API.
    wait_until(lambda: request("http://127.0.0.1:9090/api/v1/targets")["status"] == "success",
               60, "Prometheus target discovery")
    wait_until(lambda: request("http://127.0.0.1:3000/api/health")["database"] == "ok",
               60, "Grafana health")
    print("Real Compose stack passed", flush=True)


if __name__ == "__main__":
    main()
