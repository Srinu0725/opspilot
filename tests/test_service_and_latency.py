"""Regression tests using local telemetry, no live LLM or production database."""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.observability.investigator import IncidentInvestigator
from app.observability.local import LocalObservabilityProvider
from app.service_names import validate_service_name
from app import web_api
from app.llm import LLMRouter
from app.llm.gemini import GeminiProvider
from app.llm import gemini as gemini_module


def test_custom_service_without_telemetry_uses_unverified_context():
    report = IncidentInvestigator().investigate(
        "auth-api", incident_report="Login timeout after deployment. Database error."
    )
    assert report["analysis_mode"] == "report_only"
    assert report["service"] == "auth-api"
    assert report["final_report"]["observed_evidence"]["anomalies"] == []
    assert report["final_report"]["root_cause_hypotheses"][0]["confidence"]["score"] == 0
    assert report["logs"] == []
    assert report["deployment"] is None
    assert "payment_lookup" not in str(report)


def test_conflicting_report_cannot_override_service():
    report = IncidentInvestigator().investigate(
        "auth-api", incident_report="Service: payment-api\nCPU current: 99%"
    )
    assert report["service"] == "auth-api"
    assert report["final_report"]["reported_metrics"] == {}
    assert any("claims were excluded" in x for x in report["final_report"]["missing_evidence"])


def test_demo_still_correlates_evidence():
    report = IncidentInvestigator().investigate(
        "payment-api", "2026-10-19T14:35:00Z", "2026-10-19T14:55:00Z"
    )
    assert report["service"] == "payment-api"
    assert report["metric_analysis"]["metrics"]["p95_ms"]["current"] == 1460
    assert report["final_report"]["root_cause_hypotheses"][0]["confidence"]["score"] > 0


@pytest.mark.parametrize("service", ["", "../payment-api", "foo/bar", "foo\\bar", " ", "foo."])
def test_invalid_service_rejected(service):
    with pytest.raises(ValueError):
        validate_service_name(service)
    with pytest.raises(ValueError):
        LocalObservabilityProvider().get_service_metrics(service)


def fake_client(monkeypatch, generate):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-not-a-real-key")
    monkeypatch.setenv("OPSPILOT_LLM_PROVIDER", "gemini")
    monkeypatch.delenv("OPSPILOT_LLM_FALLBACK_PROVIDER", raising=False)
    monkeypatch.setenv("OPSPILOT_LLM_TIMEOUT_SECONDS", "30")
    monkeypatch.delenv("OPSPILOT_LLM_PRIMARY_TIMEOUT_SECONDS", raising=False)
    mock = MagicMock()
    mock.aio.__aenter__ = AsyncMock(return_value=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))
    mock.aio.__aexit__ = AsyncMock(return_value=False)
    factory = MagicMock(return_value=mock)
    monkeypatch.setattr(gemini_module.genai, "Client", factory)
    return factory


def test_model_latency_recorded_and_bounded(monkeypatch):
    generate = AsyncMock(return_value=SimpleNamespace(text="Evidence needed"))
    factory = fake_client(monkeypatch, generate)
    response = asyncio.run(web_api.chat(web_api.ChatRequest(question="What do we know?")))
    assert response["answer"] == "Evidence needed"
    assert response["latency_ms"] >= 0
    assert generate.await_count == 1
    assert factory.call_args.kwargs["http_options"].retry_options.attempts == 1
    assert generate.call_args.kwargs["config"].max_output_tokens == 1024


def test_model_total_timeout_cancels_await(monkeypatch):
    async def slow(**kwargs):
        await asyncio.sleep(10)

    fake_client(monkeypatch, slow)
    monkeypatch.setattr(web_api, "build_router_from_env", lambda: LLMRouter(
        GeminiProvider("fake", "gemini-test"), total_timeout_seconds=0.05
    ))
    started = time.perf_counter()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(web_api.chat(web_api.ChatRequest(question="Investigate evidence")))
    assert exc.value.status_code == 504
    assert time.perf_counter() - started < 2
