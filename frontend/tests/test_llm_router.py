"""Offline provider contract, failover and API integration tests."""
import asyncio
import json
import time
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.llm import LLMError, LLMProvider, LLMRequest, LLMRouter, build_router_from_env
from app.llm.groq import GroqProvider
from app.llm.schemas import ProviderResult, TokenUsage
from app import web_api

REQUEST = LLMRequest(prompt="Find the missing evidence.", system_instruction="Only use supplied evidence.")


class FakeProvider(LLMProvider):
    def __init__(self, name, *, failure=None, delay=0, answer="Evidence needed"):
        self.name = name
        self.model = f"{name}-mock"
        self.failure = failure
        self.delay = delay
        self.answer = answer
        self.calls = 0
        self.budgets = []

    async def generate(self, request, *, timeout_seconds):
        self.calls += 1
        self.budgets.append(timeout_seconds)
        await asyncio.sleep(self.delay)
        if self.failure:
            raise self.failure
        return ProviderResult(
            answer=self.answer,
            usage=TokenUsage(prompt_tokens=18, completion_tokens=3, total_tokens=21),
            finish_reason="STOP",
        )


def test_primary_success_does_not_call_fallback():
    first, second = FakeProvider("gemini"), FakeProvider("groq")
    result = asyncio.run(LLMRouter(first, second).generate(REQUEST))
    assert result.provider == "gemini"
    assert result.answer == "Evidence needed"
    assert result.fallback_used is False
    assert result.usage.total_tokens == 21
    assert [x.outcome for x in result.attempts] == ["success"]
    assert first.calls == 1 and second.calls == 0


@pytest.mark.parametrize("kind", ["timeout", "rate_limit", "unavailable"])
def test_transient_failure_can_fail_over(kind):
    first = FakeProvider("gemini", failure=LLMError(kind))
    second = FakeProvider("groq")
    result = asyncio.run(LLMRouter(first, second).generate(REQUEST))
    assert result.provider == "groq"
    assert result.fallback_used
    assert [x.outcome for x in result.attempts] == [kind, "success"]
    assert first.calls == second.calls == 1


@pytest.mark.parametrize("kind", ["authentication", "invalid_request", "configuration", "blocked", "empty_response", "unexpected"])
def test_permanent_or_safety_failures_never_fail_over(kind):
    first = FakeProvider("gemini", failure=LLMError(kind))
    second = FakeProvider("groq")
    with pytest.raises(LLMError) as caught:
        asyncio.run(LLMRouter(first, second).generate(REQUEST))
    assert caught.value.kind == kind
    assert second.calls == 0


def test_timeout_allows_fallback_with_remaining_budget():
    first = FakeProvider("gemini", delay=10)
    second = FakeProvider("groq")
    result = asyncio.run(LLMRouter(first, second, total_timeout_seconds=.3, primary_timeout_seconds=.03).generate(REQUEST))
    assert result.fallback_used
    assert result.attempts[0].outcome == "timeout"
    assert 0 < second.budgets[0] < .3


def test_total_deadline_cancels_both_attempts():
    first, second = FakeProvider("gemini", delay=10), FakeProvider("groq", delay=10)
    started = time.perf_counter()
    with pytest.raises(LLMError) as caught:
        asyncio.run(LLMRouter(first, second, total_timeout_seconds=.1, primary_timeout_seconds=.04).generate(REQUEST))
    assert caught.value.kind == "timeout"
    assert [x.outcome for x in caught.value.attempts] == ["timeout", "timeout"]
    assert time.perf_counter() - started < 1.0


def test_caller_cancellation_is_not_fallback():
    first, second = FakeProvider("gemini", delay=10), FakeProvider("groq")
    async def run():
        task = asyncio.create_task(LLMRouter(first, second).generate(REQUEST))
        await asyncio.sleep(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(run())
    assert first.calls == 1 and second.calls == 0


@pytest.fixture
def clean_config(monkeypatch):
    keys = (
        "OPSPILOT_LLM_PROVIDER", "OPSPILOT_LLM_FALLBACK_PROVIDER",
        "OPSPILOT_LLM_TIMEOUT_SECONDS", "OPSPILOT_LLM_PRIMARY_TIMEOUT_SECONDS",
        "GOOGLE_API_KEY", "GEMINI_API_KEY", "GEMINI_MODEL", "GROQ_API_KEY", "GROQ_MODEL",
    )
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "fake-gemini-key")
    return monkeypatch


def test_default_uses_flash_lite_and_does_not_enable_groq(clean_config):
    clean_config.setenv("GROQ_API_KEY", "fake-groq-key")
    clean_config.setenv("GROQ_MODEL", "groq-test")
    router = build_router_from_env()
    assert router.primary.name == "gemini"
    assert router.primary.model == "gemini-3.5-flash-lite"
    assert router.fallback is None


def test_explicit_fallback_requires_credentials_and_model(clean_config):
    clean_config.setenv("OPSPILOT_LLM_FALLBACK_PROVIDER", "groq")
    with pytest.raises(LLMError) as caught:
        build_router_from_env()
    assert caught.value.kind == "configuration"
    clean_config.setenv("GROQ_API_KEY", "fake-key")
    clean_config.setenv("GROQ_MODEL", "fake-model")
    router = build_router_from_env()
    assert router.fallback.name == "groq"
    assert router.primary_timeout_seconds == 15


def test_explicit_groq_primary_needs_no_gemini_key(clean_config):
    clean_config.delenv("GOOGLE_API_KEY")
    clean_config.setenv("OPSPILOT_LLM_PROVIDER", "groq")
    clean_config.setenv("GROQ_API_KEY", "fake-key")
    clean_config.setenv("GROQ_MODEL", "test-model")
    router = build_router_from_env()
    assert router.primary.name == "groq" and router.fallback is None


@pytest.mark.parametrize("value", ["abc", "nan", "inf", "0", "51"])
def test_invalid_timeout_configuration(clean_config, value):
    clean_config.setenv("OPSPILOT_LLM_TIMEOUT_SECONDS", value)
    with pytest.raises(LLMError) as caught:
        build_router_from_env()
    assert caught.value.kind == "configuration"


def test_duplicate_provider_and_invalid_fallback_budget():
    with pytest.raises(LLMError):
        LLMRouter(FakeProvider("gemini"), FakeProvider("gemini"))
    with pytest.raises(LLMError):
        LLMRouter(FakeProvider("gemini"), FakeProvider("groq"),
                  total_timeout_seconds=5, primary_timeout_seconds=5)


def test_groq_transport_and_usage():
    def handler(req):
        assert str(req.url) == GroqProvider.URL
        assert req.headers["authorization"] == "Bearer fake-key"
        body = json.loads(req.content)
        assert body["model"] == "test-model"
        assert body["max_completion_tokens"] == 1024
        assert body["messages"][0]["role"] == "system"
        assert body["messages"][1]["role"] == "user"
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "Compare latency and pool waits."}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
        })
    provider = GroqProvider("fake-key", "test-model", transport=httpx.MockTransport(handler))
    result = asyncio.run(LLMRouter(provider).generate(REQUEST))
    assert result.usage.total_tokens == 28
    assert result.answer.startswith("Compare")


@pytest.mark.parametrize("status,kind", [(429,"rate_limit"),(503,"unavailable"),(401,"authentication"),(404,"invalid_request")])
def test_groq_http_errors_are_sanitized(status, kind):
    provider = GroqProvider("fake-key", "test-model", transport=httpx.MockTransport(
        lambda request: httpx.Response(status, json={"error": "private provider details"})
    ))
    with pytest.raises(LLMError) as caught:
        asyncio.run(LLMRouter(provider).generate(REQUEST))
    assert caught.value.kind == kind
    assert "private provider details" not in str(caught.value)


def test_groq_content_filter_does_not_use_fallback():
    provider = GroqProvider("fake-key", "test-model", transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"choices":[{"message":{"content":None},"finish_reason":"content_filter"}]})
    ))
    other = FakeProvider("gemini")
    with pytest.raises(LLMError) as caught:
        asyncio.run(LLMRouter(provider, other).generate(REQUEST))
    assert caught.value.kind == "blocked"
    assert other.calls == 0


def test_chat_response_contract_and_failure_status(monkeypatch):
    app = FastAPI()
    app.include_router(web_api.router)
    # Test actual HTTP JSON serialization and status codes without network LLM calls.
    with TestClient(app) as client:
        monkeypatch.setattr(web_api, "build_router_from_env", lambda: LLMRouter(FakeProvider("gemini")))
        response = client.post("/api/chat", json={"question":"What happened?", "context":{"service":"payment-api"}})
        assert response.status_code == 200
        body = response.json()
        assert body["answer"] == "Evidence needed"
        assert body["model"] == "gemini-mock"
        assert body["provider"] == "gemini"
        assert body["latency_ms"] >= 0
        monkeypatch.setattr(web_api, "build_router_from_env", lambda: LLMRouter(FakeProvider("gemini", failure=LLMError("timeout"))))
        response = client.post("/api/chat", json={"question":"What happened?"})
        assert response.status_code == 504
        assert "deadline" in response.json()["detail"]


def test_gemini_sdk_rate_limit_can_fall_back(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from google.genai import errors
    from app.llm import gemini as module

    sdk = MagicMock()
    generate = AsyncMock(side_effect=errors.ClientError(
        429, {"error": {"code": 429, "message": "private upstream details", "status": "RESOURCE_EXHAUSTED"}},
    ))
    sdk.aio.__aenter__ = AsyncMock(return_value=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))
    sdk.aio.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(module.genai, "Client", MagicMock(return_value=sdk))
    router = LLMRouter(module.GeminiProvider("fake-key", "gemini-test"), FakeProvider("groq"))
    result = asyncio.run(router.generate(REQUEST))
    assert result.fallback_used
    assert result.attempts[0].outcome == "rate_limit"
    assert result.attempts[0].upstream_status == 429
    assert generate.await_count == 1


def test_gemini_safety_block_does_not_fail_over(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from app.llm import gemini as module

    response = SimpleNamespace(
        candidates=[SimpleNamespace(finish_reason="SAFETY")],
        prompt_feedback=None, text=None,
    )
    sdk = MagicMock()
    sdk.aio.__aenter__ = AsyncMock(return_value=SimpleNamespace(
        models=SimpleNamespace(generate_content=AsyncMock(return_value=response))
    ))
    sdk.aio.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(module.genai, "Client", MagicMock(return_value=sdk))
    fallback = FakeProvider("groq")
    with pytest.raises(LLMError) as caught:
        asyncio.run(LLMRouter(module.GeminiProvider("fake-key", "gemini-test"), fallback).generate(REQUEST))
    assert caught.value.kind == "blocked"
    assert fallback.calls == 0
