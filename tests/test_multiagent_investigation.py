"""Multi-agent routing, evidence integrity, failure isolation and scenario tests."""
import asyncio
from copy import deepcopy
import json
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.observability.investigator import IncidentInvestigator
from app.investigation_agents.hypothesis_agent import verify_candidates, validate_review, review_hypotheses
from app.investigation_agents.investigation_state import AgentOutput, InvestigationState
from app.investigation_agents.supervisor import InvestigationSupervisor

from tests.investigation_scenarios import ScenarioProvider, START, END, SERVICE

@pytest.fixture(autouse=True)
def no_live_review(monkeypatch):
    monkeypatch.setenv("OPSPILOT_AGENT_LLM_REVIEW","0")


def run(kind, **kwargs):
    return IncidentInvestigator(provider=ScenarioProvider(kind, **kwargs)).investigate(SERVICE, START, END)


@pytest.mark.parametrize("kind", ["query_regression","pool_exhaustion","cpu_saturation","memory_pressure","downstream_failure","undetermined"])
def test_synthetic_top_hypothesis(kind):
    result = run(kind)
    assert result["final_report"]["root_cause_hypotheses"][0]["id"] == kind
    refs = {e["id"] for e in result["evidence_catalog"]}
    for candidate in result["rca_analysis"]["hypotheses"]:
        assert set(candidate["support_ids"]+candidate["contradiction_ids"]) <= refs
        assert 0 <= candidate["confidence"]["score"] <= .75
    assert all(not a["execution_enabled"] and a["status"]=="proposed" for a in result["proposed_actions"])
    json.dumps(result, allow_nan=False)


def test_healthy_scenario_does_not_fabricate_root_cause():
    assert run("healthy")["rca_analysis"]["hypotheses"] == []


def test_demo_agent_trace_and_persistable_report():
    result = IncidentInvestigator().investigate("payment-api", START, END)
    final = result["final_report"]
    assert final["root_cause_hypotheses"][0]["id"] == "query_regression"
    assert final["root_cause_hypotheses"][0]["confidence"]["score"] == .75
    assert any(c["id"]=="pool_exhaustion" and c["status"]=="unverified" for c in final["root_cause_hypotheses"])
    assert any(c["id"]=="cpu_saturation" and c["status"]=="contradicted" for c in final["root_cause_hypotheses"])
    states = {t["agent"]:t["status"] for t in final["agent_workflow"]["agents"]}
    assert states["metrics"] == states["logs"] == states["deployments"] == "completed"
    assert states["llm_review"] == "skipped"
    assert final["evidence_catalog"] == result["evidence_catalog"]
    assert final["proposed_actions"] == result["proposed_actions"]
    json.dumps(final, allow_nan=False)


def test_failure_is_partial_and_not_leaked():
    result=run("query_regression",fail_logs=True)
    states={t["agent"]:t["status"] for t in result["agent_workflow"]["agents"]}
    assert states["logs"]=="failed"
    assert result["metrics"]["metrics"] and result["logs"]==[]
    assert "private upstream details" not in str(result)
    assert any("logs agent" in x for x in result["final_report"]["missing_evidence"])


def test_no_sources_routes_to_report_only_not_llm(monkeypatch):
    monkeypatch.setenv("OPSPILOT_AGENT_LLM_REVIEW","1")
    result=run("no_data")
    assert result["analysis_mode"]=="report_only"
    assert result["evidence_catalog"]==[]
    states={t["agent"]:t["status"] for t in result["agent_workflow"]["agents"]}
    assert states["rca"]==states["llm_review"]=="skipped"


def test_missing_baseline_does_not_turn_current_samples_into_anomalies():
    result=run("query_regression",baseline=False)
    assert result["metric_analysis"]["status"]=="insufficient_baseline"
    assert all(m["baseline"] is None and not m["anomaly"] for m in result["metric_analysis"]["metrics"].values())
    query=result["final_report"]["root_cause_hypotheses"][0]
    assert query["id"]=="query_regression" and query["status"]=="plausible"


def test_deployment_after_window_not_used_as_evidence():
    provider=ScenarioProvider()
    provider.deployment["deployed_at"]="2026-10-19T15:00:00Z"
    result=IncidentInvestigator(provider=provider).investigate(SERVICE, START, END)
    assert result["deployment"] is None
    assert not any(x["evidence_type"]=="deployment" for x in result["evidence_catalog"])


def test_verify_rejects_fabricated_reference():
    result=run("query_regression")
    candidates=deepcopy(result["rca_analysis"]["hypotheses"])
    candidates[0]["support_ids"].append("FAKE")
    validated=verify_candidates(candidates,result["evidence_catalog"])
    assert candidates[0]["id"] not in [c["id"] for c in validated]


@pytest.mark.parametrize("raw", [
    '{"preferred_id":"fake","diagnostic_ids":[]}',
    '{"preferred_id":"pool_exhaustion","diagnostic_ids":["pool_metrics"]}',
    '{"preferred_id":"query_regression","diagnostic_ids":["run_shell"]}',
    '{"preferred_id":"query_regression","diagnostic_ids":[],"execute":true}',
    'not JSON',
])
def test_reviewer_rejects_untrusted_output(raw):
    candidates=run("query_regression")["rca_analysis"]["hypotheses"]
    with pytest.raises(ValueError):
        validate_review(raw,candidates)


def test_optional_reviewer_uses_derived_signals_not_raw_logs(monkeypatch):
    import app.llm
    monkeypatch.setenv("OPSPILOT_AGENT_LLM_REVIEW","1")
    generate=AsyncMock(return_value=SimpleNamespace(answer='{"preferred_id":"query_regression","diagnostic_ids":["query_plan"]}', model="mock",provider="gemini"))
    monkeypatch.setattr(app.llm,"build_router_from_env",lambda:SimpleNamespace(generate=generate))
    result=run("query_regression")
    assert result["agent_workflow"]["review"]["preferred_id"]=="query_regression"
    prompt=generate.call_args.args[0].prompt
    assert "query=lookup" not in prompt and "WARN" not in prompt
    assert "query_regression" in prompt and "diagnostic_ids" in prompt
    generate.assert_awaited_once()


def test_invalid_reviewer_falls_back(monkeypatch):
    import app.llm
    monkeypatch.setenv("OPSPILOT_AGENT_LLM_REVIEW","1")
    generate=AsyncMock(return_value=SimpleNamespace(answer='{"preferred_id":"invented","diagnostic_ids":[]}',model="mock",provider="gemini"))
    monkeypatch.setattr(app.llm,"build_router_from_env",lambda:SimpleNamespace(generate=generate))
    result=run("query_regression")
    assert result["rca_analysis"]["hypotheses"][0]["id"]=="query_regression"
    assert next(a for a in result["agent_workflow"]["agents"] if a["agent"]=="llm_review")["status"]=="fallback"


def test_three_independent_workers_really_overlap():
    barrier=Barrier(3,timeout=1)
    class Worker:
        def __init__(self,name):self.name=name
        def run(self,state):
            barrier.wait()
            return AgentOutput(self.name)
    supervisor=InvestigationSupervisor(InvestigationState(SERVICE,START,END),tool_budget_seconds=2)
    assert supervisor.collect([(Worker(name),None) for name in ("a","b","c")])=={"a":"a","b":"b","c":"c"}


def test_timeout_discards_late_tool_result_without_blocking_other_source():
    release=Event()
    class Slow:
        name="slow"
        def run(self,state):
            release.wait(timeout=2)
            return AgentOutput("late")
    class Fast:
        name="fast"
        def run(self,state):return AgentOutput("actual")
    supervisor=InvestigationSupervisor(InvestigationState(SERVICE,START,END),tool_budget_seconds=.05)
    try:
        assert supervisor.collect([(Slow(),None),(Fast(),None)])=={"slow":None,"fast":"actual"}
        assert supervisor.state.traces[0].status=="timeout"
    finally:
        release.set()


def test_background_handler_preserves_agent_trace(monkeypatch):
    from app.events import handlers
    store=SimpleNamespace(start_investigation=AsyncMock(),update_stage=AsyncMock(),
                          set_report=AsyncMock(),set_error=AsyncMock())
    monkeypatch.setattr(handlers,"incident_store",store)
    # Actual background route-to-report integration, with persistence boundary mocked.
    monkeypatch.setattr(handlers,"investigator",IncidentInvestigator(provider=ScenarioProvider()))
    asyncio.run(handlers.handle_incident_created({"event_id":"test","service":SERVICE,"start_time":START,"end_time":END}))
    store.set_error.assert_not_awaited()
    report=store.set_report.call_args.args[1]
    assert report["agent_workflow"]["strategy"]=="bounded_parallel_supervisor"
    assert report["root_cause_hypotheses"][0]["id"]=="query_regression"
