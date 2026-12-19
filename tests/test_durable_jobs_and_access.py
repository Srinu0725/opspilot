"""SQLite integration for transactional queues, leases, audit and role enforcement."""
import asyncio
from datetime import timedelta
import json

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, Depends, Request
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from sqlalchemy import select

from app.db.base import Base
from app.db.models import IncidentDB, InvestigationJobDB, JobAuditDB
from app.incidents.jobs import enqueue, JobStore, DurableWorker, MAX_ATTEMPTS, LEASE_SECONDS, utcnow
from app.security.access import require_access, authenticate
from app.observability.live_lab import LabObservabilityProvider,LAB_SERVICE
from app.api.routes.reviews import router as reviews_router
from app.db.session import get_db


@pytest_asyncio.fixture
async def factory(tmp_path):
    engine=create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'jobs.db'}")
    async with engine.begin() as connection:await connection.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine,expire_on_commit=False)
    await engine.dispose()


async def add(factory,id="one",report=None):
    async with factory() as session:
        return await enqueue(session,incident_id=id,service="payment-api",description="Slow",
            severity="high",start_time=None,end_time=None,metadata={},actor="alice",report_text=report)


async def inspect(factory,id="one"):
    async with factory() as session:
        i=await session.get(IncidentDB,id)
        j=await session.get(InvestigationJobDB,id)
        audit=(await session.execute(select(JobAuditDB).where(JobAuditDB.incident_id==id))).scalars().all()
        return i,j,audit


@pytest.mark.asyncio
async def test_enqueue_claim_complete_and_audit(factory):
    await add(factory)
    i,j,events=await inspect(factory)
    assert i.status=="CREATED" and j.state=="queued" and events[0].actor=="alice"
    store=JobStore(factory)
    claim=await store.claim()
    assert claim.attempt==1
    assert await store.claim() is None
    assert await store.heartbeat(claim,[{"agent":"metrics","status":"completed"}])
    i,j,_=await inspect(factory)
    assert j.progress[0]["agent"]=="metrics"
    assert await store.complete(claim,{"result":"actual"})
    i,j,events=await inspect(factory)
    assert i.report=={"result":"actual"} and i.status=="COMPLETED" and j.state=="completed"
    assert j.payload=={} and not j.lease_token
    assert {e.event for e in events}=={"queued","claimed","completed"}
    assert not await store.complete(claim,{"result":"stale"})


@pytest.mark.asyncio
async def test_two_workers_cannot_claim_same_job(factory):
    await add(factory)
    claims=await asyncio.gather(JobStore(factory).claim(),JobStore(factory).claim())
    assert sum(c is not None for c in claims)==1


@pytest.mark.asyncio
async def test_expired_lease_recovers_and_fences_stale_worker(factory):
    await add(factory)
    now=utcnow()+timedelta(seconds=1)
    a=await JobStore(factory).claim(now)
    later=now+timedelta(seconds=LEASE_SECONDS+1)
    b=await JobStore(factory).claim(later)
    assert b.attempt==2 and a.token!=b.token
    assert not await JobStore(factory).complete(a,{"stale":True},later)
    assert not await JobStore(factory).heartbeat(a,[],later)
    assert await JobStore(factory).complete(b,{"new":True},later)
    i,_,_=await inspect(factory)
    assert i.report=={"new":True}


@pytest.mark.asyncio
async def test_cancel_discards_late_result(factory):
    await add(factory)
    store=JobStore(factory)
    a=await store.claim()
    assert await store.cancel("one","bob")=="cancelled"
    assert await store.cancel("one","bob")=="cancelled"
    assert not await store.complete(a,{"late":True})
    i,j,audit=await inspect(factory)
    assert i.status=="CANCELLED" and i.report is None and j.payload=={}
    assert len([e for e in audit if e.event=="cancelled" and e.actor=="bob"])==1


@pytest.mark.asyncio
async def test_retry_budget_and_backoff(factory):
    await add(factory)
    now=utcnow()+timedelta(seconds=1)
    store=JobStore(factory)
    for attempt in range(1,MAX_ATTEMPTS+1):
        claim=await store.claim(now)
        assert claim.attempt==attempt
        assert await store.retry(claim,now=now)
        assert await store.claim(now) is None
        now+=timedelta(seconds=20)
    i,j,_=await inspect(factory)
    assert i.status=="FAILED" and j.state=="failed" and j.payload=={}


@pytest.mark.asyncio
async def test_exhausted_crash_recovery_marks_terminal(factory):
    await add(factory)
    store=JobStore(factory)
    now=utcnow()+timedelta(seconds=1)
    for _ in range(MAX_ATTEMPTS):
        assert await store.claim(now)
        now+=timedelta(seconds=LEASE_SECONDS+1)
    assert await store.claim(now) is None
    i,j,_=await inspect(factory)
    assert i.status=="FAILED" and j.state=="failed"


@pytest.mark.asyncio
async def test_upload_payload_survives_restart_and_worker_persists_result(factory):
    await add(factory,report="User reported query slowdown")
    claim=await JobStore(factory).claim()
    assert claim.payload["description"]=="User reported query slowdown"
    def run(claim,emit):
        emit({"agent":"metrics","status":"completed"})
        return {"source":"test","text_received":bool(claim.payload["description"])}
    await DurableWorker(JobStore(factory),run).process(claim)
    i,j,_=await inspect(factory)
    assert i.report["text_received"] and j.payload=={}


@pytest.fixture
def access_env(monkeypatch):
    keys={"alice":{"token":"v"*32,"role":"viewer"},"bob":{"token":"e"*32,"role":"engineer"},"ops":{"token":"o"*32,"role":"operator"}}
    monkeypatch.setenv("OPSPILOT_ACCESS_KEYS",json.dumps(keys))
    return {name:{"Authorization":"Bearer "+entry["token"]} for name,entry in keys.items()}


def test_access_roles_fail_closed(access_env,monkeypatch):
    app=FastAPI(dependencies=[Depends(require_access)])
    @app.get("/health")
    def health():return {}
    @app.get("/incidents/one")
    def read(request:Request):return {"actor":request.state.principal.name}
    @app.post("/incidents")
    def write():return {}
    @app.post("/api/runbook")
    def runbook():return {}
    @app.post("/incidents/one/reviews")
    def review():return {}
    @app.post("/api/mcp/call")
    def mcp():return {}
    with TestClient(app) as c:
        assert c.get("/health").status_code==200
        assert c.get("/incidents/one").status_code==401
        assert c.get("/incidents/one",headers=access_env["alice"]).json()["actor"]=="alice"
        assert c.post("/incidents",headers=access_env["alice"]).status_code==403
        assert c.post("/api/runbook",headers=access_env["alice"]).status_code==200
        assert c.post("/incidents",headers=access_env["bob"]).status_code==200
        assert c.post("/incidents/one/reviews",headers=access_env["bob"]).status_code==403
        assert c.post("/api/mcp/call",headers=access_env["bob"]).status_code==403
        assert c.post("/incidents/one/reviews",headers=access_env["ops"]).status_code==200
        monkeypatch.setenv("OPSPILOT_ACCESS_KEYS","")
        assert c.get("/incidents/one",headers=access_env["ops"]).status_code==503


def test_slow_trace_query_prioritized_and_deduplicated():
    ts=utcnow()
    seen=[]
    def transport(request):
        q=request.url.params["q"];seen.append(q)
        row=lambda id,duration:{"traceID":id*32,"rootServiceName":LAB_SERVICE,"rootTraceName":"GET /work",
                 "startTimeUnixNano":str(int(ts.timestamp()*1e9)),"durationMs":duration}
        return httpx.Response(200,json={"traces":[row("a",450)] if "trace:duration" in q else [row("a",450),row("b",22)]})
    provider=LabObservabilityProvider(transport=httpx.MockTransport(transport))
    rows=provider.search_traces(LAB_SERVICE,(ts-timedelta(seconds=30)).isoformat(),(ts+timedelta(seconds=1)).isoformat())
    assert len(seen)==2 and "trace:duration > 100ms" in seen[0]
    assert [x["duration_ms"] for x in rows]==[450,22]
