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
    assert str(reg.get_model_version_by_alias(train.MODEL_NAME,"champion").version)=="1"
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
    production=str(reg.get_model_version_by_alias(train.MODEL_NAME,"champion").version)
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
    # If an upgraded registry lacks an alias, initial training must fail closed.
    import pytest
    reg.delete_registered_model_alias(train.MODEL_NAME,"champion")
    with pytest.raises(RuntimeError, match="no champion alias"):
        train.train()
    reg.set_registered_model_alias(train.MODEL_NAME,"champion",production)


def test_confirmation_routing_and_promotion_controlled(monkeypatch):
    """Orchestration branch test: controlled metric fixtures, not measured model evidence."""
    from contextlib import contextmanager
    from types import SimpleNamespace
    import itertools
    clean=synthetic_rows(3000)
    drift=synthetic_rows(1500,3001,True,43)
    df=pd.concat([clean,drift],ignore_index=True)
    for confirmation_passes in [True,False]:
        reg=MagicMock()
        v1=SimpleNamespace(version="1",run_id="baseline",tags={"holdout_protocol":retrain.HOLDOUT_PROTOCOL,"clean_guardrail_max_id":"3000","evaluated_drift_max_id":"3000"})
        versions=[v1]
        reg.get_model_version_by_alias.return_value=v1
        reg.get_model_version.return_value=v1
        reg.search_model_versions.side_effect=lambda *_:list(versions)
        monkeypatch.setattr(retrain,"MlflowClient",lambda *_:reg)
        monkeypatch.setattr(retrain,"get_cohorts",lambda *_:("1",3000,3000,{
            "selection":{"clean":clean[clean.id%5==1],"drift":drift[drift.id%5==1]},
            "confirmation":{"clean":clean[clean.id%5==0],"drift":drift[drift.id%5==0]}}))
        monkeypatch.setattr(retrain,"get_pg",lambda:MagicMock())
        monkeypatch.setattr(retrain.pd,"read_sql",lambda *_:df)
        monkeypatch.setattr(retrain.mlflow,"set_tracking_uri",Mock())
        monkeypatch.setattr(retrain.mlflow,"set_experiment",Mock())
        monkeypatch.setattr(retrain.mlflow,"log_metric",Mock())
        monkeypatch.setattr(retrain.mlflow,"log_param",Mock())
        monkeypatch.setattr(retrain.mlflow,"log_params",Mock())
        monkeypatch.setattr(retrain.mlflow,"log_dict",Mock())
        monkeypatch.setattr(retrain.mlflow.sklearn,"load_model",Mock(return_value=object()))
        run_counter=itertools.count(1); run_stack=[]
        @contextmanager
        def start_run(**kwargs):
            run_id=str(next(run_counter));run_stack.append(run_id)
            try: yield SimpleNamespace(info=SimpleNamespace(run_id=run_id))
            finally: run_stack.pop()
        monkeypatch.setattr(retrain.mlflow,"start_run",start_run)
        def log_model(*args,**kwargs):
            versions.append(SimpleNamespace(version=str(len(versions)+1),run_id=run_stack[-1],tags={}))
        monkeypatch.setattr(retrain.mlflow.sklearn,"log_model",log_model)
        fit_models=[]
        def pipeline(*args,**kwargs):
            model=MagicMock();fit_models.append(model);return model
        monkeypatch.setattr(retrain,"Pipeline",pipeline)
        evaluated=[]
        def metric_fixture(rows,old,new,seed):
            buckets=set(rows.id%5);assert len(buckets)==1
            bucket=next(iter(buckets));evaluated.append((bucket,id(new),seed))
            # Deterministic controlled metric table, not derived from the model/data.
            # All selection candidates pass, but the first has larger Brier improvement.
            gain=.03 if bucket==1 and new is fit_models[0] else .02
            if bucket==0 and not confirmation_passes: gain=-.02
            metrics={}
            for name in ["brier","roc_auc","recall_at_0.15","false_positive_rate_at_0.15"]:
                delta=gain if name=="brier" else .03
                metrics[name]={"old":.2,"new":.2,"improvement":delta,"ci95_lower":delta-.005,"ci95_upper":delta+.005}
            return metrics
        monkeypatch.setattr(retrain,"evaluate",metric_fixture)
        import requests
        monkeypatch.setattr(requests,"post",Mock(return_value=MagicMock()))
        retrain.do_retrain()
        result=retrain.get_status()["result"]
        assert result["selection"]["selected"]=="original_weighted"
        assert result["finalist"]=="original_weighted"
        assert len([x for x in evaluated if x[0]==1])==6
        confirm=[x for x in evaluated if x[0]==0]
        assert len(confirm)==2 and {x[1] for x in confirm}=={id(fit_models[0])}
        promotions=[c for c in reg.set_registered_model_alias.call_args_list if c.args[1]=="champion"]
        assert result["promoted"] is confirmation_passes
        assert len(promotions)==int(confirmation_passes)
        if confirmation_passes: assert promotions[0].args[2]=="2"


def test_explicit_legacy_alias_adoption(tmp_path):
    from services.training.migrate_registry import migrate
    from unittest.mock import MagicMock
    from types import SimpleNamespace
    import pytest

    client = MagicMock()
    candidate = SimpleNamespace(version="1", current_stage="Production", tags={
        "holdout_protocol": train.HOLDOUT_PROTOCOL,
        "clean_guardrail_max_id": "3000", "evaluated_drift_max_id": "4500",
    })
    client.get_model_version.return_value = candidate
    client.get_registered_model.return_value = SimpleNamespace(aliases={})
    assert migrate(client, train.MODEL_NAME, "1") == "ready_to_migrate"
    client.set_registered_model_alias.assert_not_called()
    assert migrate(client, train.MODEL_NAME, "1", apply=True) == "migrated"
    client.set_registered_model_alias.assert_called_once_with(train.MODEL_NAME, "champion", "1")
    candidate.current_stage = "Staging"
    with pytest.raises(ValueError):
        migrate(client, train.MODEL_NAME, "1", apply=True)
    candidate.current_stage = "Production"
    client.get_registered_model.return_value = SimpleNamespace(aliases={"champion": "2"})
    with pytest.raises(ValueError):
        migrate(client, train.MODEL_NAME, "1", apply=True)
