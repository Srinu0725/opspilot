"""Deterministic streaming tests; no API keys or network service required."""
import asyncio
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import web_api
from app.llm import LLMError, LLMProvider, LLMRequest, LLMRouter
from app.llm.gemini import GeminiProvider
from app.llm.groq import GroqProvider
from app.llm.schemas import ProviderChunk, TokenUsage

REQUEST = LLMRequest(prompt="Compare two hypotheses.")


class FakeStream(LLMProvider):
    def __init__(self, name="gemini", *, before=None, after=None, start_delay=0, delay=0, finish=True):
        self.name = name
        self.model = name + "-test"
        self.before, self.after = before, after
        self.start_delay, self.delay, self.finish = start_delay, delay, finish
        self.calls = 0
        self.closed = False

    async def generate(self, request, *, timeout_seconds):
        raise AssertionError("Streaming must never call the JSON generator")

    async def stream(self, request, *, timeout_seconds):
        self.calls += 1
        try:
            await asyncio.sleep(self.start_delay)
            if self.before:
                raise LLMError(self.before)
            yield ProviderChunk(delta=" ")
            yield ProviderChunk(delta="First")
            await asyncio.sleep(self.delay)
            if self.after:
                raise LLMError(self.after)
            yield ProviderChunk(delta=" café.")
            if self.finish:
                yield ProviderChunk(finish_reason="STOP", usage=TokenUsage(total_tokens=12))
        finally:
            self.closed = True


async def collect(router):
    return [event async for event in router.stream(REQUEST)]


def test_order_text_timing_metadata_and_cleanup():
    provider, fallback = FakeStream(delay=.025), FakeStream("groq")
    events = asyncio.run(collect(LLMRouter(provider, fallback)))
    assert [e.event for e in events] == ["provider", "delta", "delta", "done"]
    assert [e.text for e in events[1:3]] == [" First", " café."]
    done = events[-1]
    assert done.result.answer == " First café."
    assert done.first_token_ms < done.result.latency_ms
    assert done.result.usage.total_tokens == 12
    assert not done.result.fallback_used
    assert provider.closed and fallback.calls == 0


@pytest.mark.parametrize("kind", ["timeout", "rate_limit", "unavailable"])
def test_failover_before_first_text(kind):
    first, second = FakeStream(before=kind), FakeStream("groq")
    events = asyncio.run(collect(LLMRouter(first, second)))
    assert events[0].provider == "groq"
    assert events[-1].result.fallback_used
    assert [a.outcome for a in events[-1].result.attempts] == [kind, "success"]
    assert first.closed and second.closed


@pytest.mark.parametrize("kind", ["blocked", "authentication", "invalid_request"])
def test_no_failover_for_permanent_failure(kind):
    first, second = FakeStream(before=kind), FakeStream("groq")
    with pytest.raises(LLMError) as caught:
        asyncio.run(collect(LLMRouter(first, second)))
    assert caught.value.kind == kind and second.calls == 0


@pytest.mark.parametrize("kind", ["timeout", "unavailable", "blocked"])
def test_partial_output_never_fails_over(kind):
    first, second = FakeStream(after=kind), FakeStream("groq")
    with pytest.raises(LLMError) as caught:
        asyncio.run(collect(LLMRouter(first, second)))
    assert caught.value.kind == kind and second.calls == 0
    assert first.closed


def test_primary_deadline_can_fail_over_before_text():
    first, second = FakeStream(start_delay=3), FakeStream("groq")
    events = asyncio.run(collect(LLMRouter(first, second, total_timeout_seconds=.3, primary_timeout_seconds=.03)))
    assert events[-1].result.fallback_used
    assert events[-1].result.attempts[0].outcome == "timeout"
    assert first.closed


def test_timeout_after_text_closes_without_fallback():
    first, second = FakeStream(delay=3), FakeStream("groq")
    with pytest.raises(LLMError) as caught:
        asyncio.run(collect(LLMRouter(first, second, total_timeout_seconds=.3, primary_timeout_seconds=.03)))
    assert caught.value.kind == "timeout" and second.calls == 0
    assert first.closed


def test_truncated_stream_is_not_success():
    with pytest.raises(LLMError) as caught:
        asyncio.run(collect(LLMRouter(FakeStream(finish=False))))
    assert caught.value.kind == "unavailable"


def test_consumer_close_releases_provider():
    provider = FakeStream(delay=10)
    async def go():
        stream = LLMRouter(provider).stream(REQUEST)
        assert (await anext(stream)).event == "provider"
        assert (await anext(stream)).event == "delta"
        await stream.aclose()
    asyncio.run(go())
    assert provider.closed


def test_cancel_while_waiting_closes_provider():
    provider = FakeStream(start_delay=10)
    async def go():
        task = asyncio.create_task(collect(LLMRouter(provider)))
        await asyncio.sleep(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(go())
    assert provider.closed


def test_gemini_real_stream_sdk_contract(monkeypatch):
    from app.llm import gemini as module
    async def upstream():
        yield NS(candidates=[NS(content=NS(parts=[NS(text="hidden", thought=True), NS(text="One", thought=False)]), finish_reason=None)])
        yield NS(candidates=[NS(content=NS(parts=[NS(text=" two", thought=False)]), finish_reason="STOP")],
                 usage_metadata=NS(total_token_count=8))
    sdk = MagicMock()
    generate_stream = AsyncMock(return_value=upstream())
    sdk.aio.__aenter__ = AsyncMock(return_value=NS(models=NS(generate_content_stream=generate_stream)))
    sdk.aio.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(module.genai, "Client", MagicMock(return_value=sdk))
    events = asyncio.run(collect(LLMRouter(GeminiProvider("fake", "gemini-test"))))
    assert events[-1].result.answer == "One two"
    assert events[-1].result.usage.total_tokens == 8
    generate_stream.assert_awaited_once()
    sdk.aio.__aexit__.assert_awaited_once()


def groq_wire(complete=True):
    def frame(data):
        return "data: " + json.dumps(data) + "\n\n"
    wire = frame({"choices":[{"delta":{"reasoning":"secret","content":"One"}}]})
    wire += frame({"choices":[{"delta":{"content":" two"},"finish_reason":"stop"}],"x_groq":{"usage":{"total_tokens":10}}})
    return wire + ("data: [DONE]\n\n" if complete else "")


@pytest.mark.parametrize("complete", [True, False])
def test_groq_transport_stream_contract(complete):
    def handler(request):
        body = json.loads(request.content)
        assert body["stream"] is True
        assert request.headers["Accept"] == "text/event-stream"
        return httpx.Response(200, headers={"content-type":"text/event-stream"}, text=groq_wire(complete))
    provider = GroqProvider("fake", "groq-test", transport=httpx.MockTransport(handler))
    if complete:
        events = asyncio.run(collect(LLMRouter(provider)))
        assert events[-1].result.answer == "One two"
        assert events[-1].result.usage.total_tokens == 10
    else:
        with pytest.raises(LLMError) as caught:
            asyncio.run(collect(LLMRouter(provider)))
        assert caught.value.kind == "unavailable"


def parse_events(response):
    return [(frame.splitlines()[0][7:], json.loads(frame.splitlines()[1][6:]))
            for frame in response.text.split("\n\n") if frame]


def test_http_stream_success_and_partial_error(monkeypatch):
    app = FastAPI()
    app.include_router(web_api.router)
    with TestClient(app) as client:
        monkeypatch.setattr(web_api, "build_router_from_env", lambda: LLMRouter(FakeStream()))
        response = client.post("/api/chat/stream", json={"question":"Compare hypotheses."})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["x-accel-buffering"] == "no"
        events = parse_events(response)
        assert [e[0] for e in events] == ["start", "provider", "delta", "delta", "done"]
        assert events[-1][1]["model"] == "gemini-test"
        assert "first_token_ms" in events[-1][1] and "answer" not in events[-1][1]
        monkeypatch.setattr(web_api, "build_router_from_env", lambda: LLMRouter(FakeStream(after="unavailable")))
        events = parse_events(client.post("/api/chat/stream", json={"question":"Compare hypotheses."}))
        assert events[-1][0] == "error"
        assert events[-1][1]["partial"] is True and events[-1][1]["code"] == "unavailable"


def test_configuration_error_before_sse_headers(monkeypatch):
    app = FastAPI()
    app.include_router(web_api.router)
    def fail():
        raise LLMError("configuration")
    monkeypatch.setattr(web_api, "build_router_from_env", fail)
    with TestClient(app) as client:
        response = client.post("/api/chat/stream", json={"question":"Compare hypotheses."})
        assert response.status_code == 503
        assert response.headers["content-type"].startswith("application/json")
