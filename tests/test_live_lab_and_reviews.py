"""Offline protocol, workload, workflow progress and approval persistence tests."""
import asyncio
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
import importlib.util
import time
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.db.base import Base
from app.db.models import IncidentDB
from app.db.session import get_db
from app.api.routes.reviews import router as review_router
from app.incidents.progress import callback, snapshot, finish
from app.investigation_agents.investigation_state import InvestigationState, AgentOutput
from app.investigation_agents.supervisor import InvestigationSupervisor
from app.observability.live_lab import LabObservabilityProvider, RoutedObservabilityProvider, LAB_SERVICE, window
from app.observability.investigator import IncidentInvestigator

START="2026-10-19T14:35:00Z"
END="2026-10-19T14:36:00Z"
START_TS=datetime.fromisoformat(START.replace("Z","+00:00")).timestamp()
END_TS=START_TS+60
TRACE_ID="a"*32


def handler(request):
    path=request.url.path
    params=request.url.params
    if path=="/api/v1/query_range":
        assert 'service="lab-payment-api"' in params["query"]
        start=float(params["start"])
        # Historical baseline is genuinely separated from incident readings.
        high=start>=START_TS
        return httpx.Response(200,json={"status":"success","data":{"resultType":"matrix","result":[
            {"metric":{"service":LAB_SERVICE,"__name__":"opspilot_lab_p95_ms"},"values":[[start,"500" if high else "30"],[start+5,"510" if high else "32"]]},
            {"metric":{"service":LAB_SERVICE,"__name__":"opspilot_lab_database_latency_ms"},"values":[[start,"450" if high else "8"],[start+5,"451" if high else "9"]]},
            {"metric":{"service":"payment-api","__name__":"opspilot_lab_cpu_percent"},"values":[[start,"99"]]}
        ]}})
    if path=="/loki/api/v1/query_range":
        assert "isolated-lab" in params["query"]
        return httpx.Response(200,json={"status":"success","data":{"resultType":"streams","result":[
            {"stream":{"service":LAB_SERVICE,"environment":"isolated-lab"},"values":[[str(int((START_TS+10)*1e9)),"WARN database query latency=450ms query=payment_lookup"]]},
            {"stream":{"service":"unrelated","environment":"isolated-lab"},"values":[[str(int((START_TS+10)*1e9)),"ERROR unrelated"]]}
        ]}})
    if path=="/api/search":
        assert "resource.service.name" in params["q"]
        return httpx.Response(200,json={"traces":[
            {"traceID":TRACE_ID,"rootServiceName":LAB_SERVICE,"rootTraceName":"GET /work","startTimeUnixNano":str(int((START_TS+8)*1e9)),"durationMs":501},
            {"traceID":"b"*32,"rootServiceName":"other","startTimeUnixNano":str(int((START_TS+8)*1e9)),"durationMs":1}
        ]})
    return httpx.Response(404)


def lab():
    return LabObservabilityProvider(transport=httpx.MockTransport(handler))


def test_provider_range_merge_and_service_filter():
    provider=lab()
    metrics=provider.get_service_metrics(LAB_SERVICE,START,END)
    assert metrics["source"]=="runtime_lab"
    assert len(metrics["metrics"])==2
    assert metrics["metrics"][0]["database_latency_ms"]==450
    assert "cpu_percent" not in metrics["metrics"][0]
    assert provider.search_logs(LAB_SERVICE,"payment_lookup",START,END)[0].endswith("query=payment_lookup")
    assert len(provider.search_logs(LAB_SERVICE,None,START,END))==1
    assert provider.search_traces(LAB_SERVICE,START,END)[0]["trace_id"]==TRACE_ID
    assert len(provider.search_traces(LAB_SERVICE,START,END))==1


def test_lab_service_allowlist_and_range_bound():
    with pytest.raises(ValueError):
        lab().get_service_metrics('other"}',START,END)
    with pytest.raises(ValueError):
        window("2026-10-19T00:00:00Z",END)
    with pytest.raises(ValueError):
        window(END,START)


def test_disabled_lab_never_falls_back(monkeypatch):
    monkeypatch.setenv("OPSPILOT_LAB_ENABLED","0")
    provider=RoutedObservabilityProvider(lab=lab())
    assert provider.get_service_metrics(LAB_SERVICE,START,END)["metrics"]==[]
    assert provider.search_logs(LAB_SERVICE,None,START,END)==[]
    assert not provider.supports_traces(LAB_SERVICE)
    assert provider.get_service_metrics("payment-api")["source"]=="local_fixture"


def test_live_investigation_source_and_no_fake_deployment(monkeypatch):
    monkeypatch.setenv("OPSPILOT_LAB_ENABLED","1")
    monkeypatch.setenv("OPSPILOT_AGENT_LLM_REVIEW","0")
    provider=RoutedObservabilityProvider(lab=lab())
    result=IncidentInvestigator(provider=provider).investigate(LAB_SERVICE,START,END)
    assert result["telemetry_source"]==result["final_report"]["telemetry_source"]=="runtime_lab"
    assert result["deployment"] is None
    assert result["traces"][0]["trace_id"]==TRACE_ID
    assert result["rca_analysis"]["hypotheses"][0]["id"]=="query_regression"
    assert result["metric_analysis"]["metrics"]["database_latency_ms"]["baseline"]==8.5
    assert next(a for a in result["agent_workflow"]["agents"] if a["agent"]=="traces")["status"]=="completed"


def test_unavailable_lab_sources_fail_closed(monkeypatch):
    monkeypatch.setenv("OPSPILOT_LAB_ENABLED","1")
    bad=LabObservabilityProvider(transport=httpx.MockTransport(lambda request:httpx.Response(503,text="SECRET ERROR")))
    result=IncidentInvestigator(provider=RoutedObservabilityProvider(lab=bad)).investigate(LAB_SERVICE,START,END)
    assert result["analysis_mode"]=="report_only"
    assert result["telemetry_source"]=="runtime_lab"
    assert not result["evidence_catalog"]
    assert "SECRET ERROR" not in str(result)
    assert next(x for x in result["agent_workflow"]["agents"] if x["agent"]=="metrics")["status"]=="failed"


def test_progress_publishes_fast_source_before_slow_source_finishes():
    release=Event()
    observed=Event()
    i="progress-test"
    emit=callback(i)
    def listener(event):
        emit(event)
        if event["agent"]=="fast" and event["status"]=="completed":observed.set()
    class Slow:
        name="slow"
        def run(self,state):
            release.wait(2)
            return AgentOutput("slow")
    class Fast:
        name="fast"
        def run(self,state):return AgentOutput("fast")
    supervisor=InvestigationSupervisor(InvestigationState("test",START,END),tool_budget_seconds=3,progress=listener)
    thread=Thread(target=lambda:supervisor.collect([(Slow(),None),(Fast(),None)]))
    thread.start()
    try:
        assert observed.wait(1)
        assert {x["agent"]:x["status"] for x in snapshot(i)}=={"slow":"running","fast":"completed"}
    finally:
        release.set();thread.join(3);finish(i)
    assert snapshot(i)==[]


def test_progress_ignores_late_status_and_scopes_per_incident():
    emit=callback("a")
    other=callback("b")
    emit({"agent":"metrics","status":"timeout"})
    emit({"agent":"metrics","status":"running"})
    other({"agent":"metrics","status":"completed"})
    try:
        assert snapshot("a")[0]["status"]=="timeout"
        assert snapshot("b")[0]["status"]=="completed"
    finally:
        finish("a");finish("b")


def import_lab():
    spec=importlib.util.spec_from_file_location("lab_workload",Path(__file__).resolve().parents[1]/"telemetry/lab/server.py")
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_instrumented_workload_actually_measures_delay_and_creates_trace():
    mod=import_lab()
    before=mod.workload()[1]["duration_ms"]
    mod.MODE="query_regression"
    status,after=mod.workload()
    assert status==200 and after["duration_ms"]>=350 and after["duration_ms"]>before
    metrics=mod.metric_text()
    assert 'opspilot_lab_database_latency_ms{service="lab-payment-api"}' in metrics
    _,trace=mod.EXPORTS.get_nowait()
    assert len(trace["resourceSpans"][0]["scopeSpans"][0]["spans"])==3
    log,trace=mod.EXPORTS.get_nowait()
    assert "WARN database query" in log["streams"][0]["values"][0][1]
    spans=trace["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert spans[1]["parentSpanId"]==spans[0]["spanId"]
    assert (int(spans[1]["endTimeUnixNano"])-int(spans[1]["startTimeUnixNano"]))>=350_000_000


@pytest.fixture
def review_app(tmp_path,monkeypatch):
    engine=create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'review.db'}")
    factory=async_sessionmaker(engine,expire_on_commit=False)
    async def setup():
        async with engine.begin() as conn:await conn.run_sync(Base.metadata.create_all)
        async with factory() as s:
            s.add(IncidentDB(incident_id="incident-1",service="payment-api",status="COMPLETED",stage="REPORT_GENERATED",
                             created_at=datetime.now(timezone.utc),report={"proposed_actions":[
                {"id":"query_plan","description":"Compare query plans","risk":"operator_review","status":"proposed","execution_enabled":False},
                {"id":"logs","description":"Read logs","risk":"read_only","status":"proposed","execution_enabled":False}]}))
            await s.commit()
        await engine.dispose()
    asyncio.run(setup())
    app=FastAPI()
    app.include_router(review_router)
    async def session():
        async with factory() as db:yield db
    app.dependency_overrides[get_db]=session
    monkeypatch.setenv("OPSPILOT_REVIEW_TOKEN","t"*32)
    with TestClient(app) as client:
        yield client
    asyncio.run(engine.dispose())


def test_review_auth_and_disable(review_app,monkeypatch):
    path="/incidents/incident-1/reviews"
    assert review_app.get(path).status_code==401
    assert review_app.get(path,headers={"Authorization":"Bearer wrong"}).status_code==401
    monkeypatch.delenv("OPSPILOT_REVIEW_TOKEN")
    assert review_app.get(path).status_code==503


def test_review_persistence_idempotence_and_no_execution(review_app):
    path="/incidents/incident-1/reviews"
    auth={"Authorization":"Bearer "+"t"*32}
    payload={"action_id":"query_plan","decision":"approved","reason":"Compare with baseline only."}
    result=review_app.post(path,headers=auth,json=payload)
    assert result.status_code==200
    assert result.json()["decision"]=="approved" and result.json()["execution_enabled"] is False
    repeat=review_app.post(path,headers=auth,json=payload)
    assert repeat.status_code==200 and repeat.json()==result.json()
    assert review_app.post(path,headers=auth,json={**payload,"decision":"rejected"}).status_code==409
    assert review_app.get(path,headers=auth).json()["reviews"]==[result.json()]
    assert review_app.post(path,headers=auth,json={**payload,"action_id":"unknown"}).status_code==422
    assert review_app.post(path,headers=auth,json={**payload,"action_id":"logs"}).status_code==422
    assert review_app.post(path,headers=auth,json={**payload,"execute":True}).status_code==422
