"""SQLite MLflow, real Evidently and ASGI; Postgres/HTTP transport replaced locally."""
import os
import time
from unittest.mock import MagicMock, Mock
os.environ.update({"POSTGRES_HOST":"unused","POSTGRES_PORT":"5432","POSTGRES_DB":"test","POSTGRES_USER":"test","POSTGRES_PASSWORD":"test","REDIS_HOST":"unused","REDIS_PORT":"6379","MLFLOW_TRACKING_URI":"sqlite://","REPORT_DIR":"/tmp/mlops-test-reports","OMP_NUM_THREADS":"2","EVIDENTLY_DISABLE_TELEMETRY":"1","DO_NOT_TRACK":"1"})
import mlflow
import numpy as np
import pandas as pd
from fastapi.testclient import TestClient
from services.data_simulator import simulator
from services.training import train
from services.retraining import retrain_service as retrain
from services.serving import main as serving
from services.monitoring import monitor

def synthetic_rows(n,start=1,drift=False,seed=42):
    rng=np.random.default_rng(seed)
    return pd.DataFrame([{"id":i,**simulator.generate_row(drift=drift,rng=rng)} for i in range(start,start+n)])

def test_lifecycle(tmp_path,monkeypatch):
    uri=f"sqlite:///{tmp_path/'tracking.db'}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI",uri)
    for mod in [train,retrain,serving]: monkeypatch.setattr(mod,"MLFLOW_URI",uri)
    monkeypatch.chdir(tmp_path)
    mlflow.set_tracking_uri(uri)
    clean=synthetic_rows(3000)
    drift=synthetic_rows(1500,3001,True,43)
    df=pd.concat([clean,drift],ignore_index=True)
    monkeypatch.setattr(train,"load_data",lambda **_:clean)
    assert train.train()
    reg=mlflow.MlflowClient(uri)
    assert str(reg.get_latest_versions(train.MODEL_NAME,stages=["Production"])[0].version)=="1"
    sink=MagicMock()
    monkeypatch.setattr(serving,"get_pg",lambda:sink)
    serving._model,serving._model_version=serving.load_model()
    sc=TestClient(serving.app)
    payload=clean.iloc[0][serving.FEATURES].to_dict()
    assert sc.get("/health").json()["model_version"]=="1"
    times=[]
    for _ in range(100):
        t=time.perf_counter();r=sc.post("/predict",json=payload);times.append((time.perf_counter()-t)*1000)
        assert r.status_code==200 and r.json()["model_version"]=="1"
    assert sc.post("/predict",json={**payload,"age":0}).status_code==422
    assert "loan_prediction_requests_total" in sc.get("/metrics").text
    assert sink.commit.call_count==100
    print(f"100 local ASGI predictions: p50={np.median(times):.3f}ms p95={np.percentile(times,95):.3f}ms")
    monkeypatch.setattr(monitor,"REPORT_DIR",str(tmp_path))
    monkeypatch.setattr(monitor,"get_pg",lambda:sink)
    monkeypatch.setattr(monitor,"load_reference",lambda _:clean[monitor.FEATURES].head(500))
    monkeypatch.setattr(monitor,"load_current",lambda _:drift[monitor.FEATURES].tail(300))
    monkeypatch.setattr(monitor,"_last_retrain_triggered",0.0)
    monkeypatch.setattr(retrain,"get_pg",lambda:sink)
    monkeypatch.setattr(retrain.pd,"read_sql",lambda *_:df)
    rc=TestClient(retrain.app)
    def local_post(url,**kwargs):
        if url.endswith("/retrain"): return rc.post("/retrain")
        if url.endswith("/reload"): return sc.post("/reload")
        raise AssertionError(url)
    post=Mock(side_effect=local_post)
    monkeypatch.setattr(monitor.requests,"post",post)
    monitor.run_drift_check()
    assert sum(call.args[0].endswith("/retrain") for call in post.call_args_list)==1
    import json
    metric=next(x for x in json.loads(next(tmp_path.glob("drift_report_*.json")).read_text())["metrics"] if x["metric"]=="DatasetDriftMetric")
    share=metric["result"]["share_of_drifted_columns"]
    assert share>=monitor.DRIFT_THRESHOLD
    print(f"drift {share:.4f} vs {monitor.DRIFT_THRESHOLD}")
    status=rc.get("/status").json()
    assert status["status"]=="completed",status
    ev=status["result"]
    assert len(ev["trials"])==3 and all("error" not in x for x in ev["trials"].values()),ev
    for part in ["selection","confirmation"]:
        assert ev["cohorts"][part]["clean"]["rows"]==600
        assert ev["cohorts"][part]["drift"]["rows"]==300
    if ev["selection"]["selected"] is None:
        assert "confirmation" not in ev and not ev["promoted"]
    else:
        assert ev["finalist"]==ev["selection"]["selected"]
        assert ev["promoted"]==all(g["pass"] for g in ev["gates"].values())
    production=str(reg.get_latest_versions(train.MODEL_NAME,stages=["Production"])[0].version)
    assert production==(ev["version"] if ev["promoted"] else "1")
    assert sc.post("/reload").json()["version"]==production
    assert sc.post("/predict",json=payload).json()["model_version"]==production
    print("decision:",json.dumps(ev))
    assert ev["evaluated_drift_max_id"]==4500
    assert rc.post("/retrain").json()["status"]=="triggered"
    next_ev=rc.get("/status").json()["result"]
    assert next_ev["reason"]=="insufficient_fresh_holdout"
    assert next_ev["cohorts"]["confirmation"]["drift"]["rows"]==0
    assert len(reg.search_model_versions(f"name='{train.MODEL_NAME}'"))==4
