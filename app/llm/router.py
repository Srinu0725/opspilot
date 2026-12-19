"""Explicit, deadline-bounded provider routing for chat and future agents."""
import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing
import logging
import math
import os
import time

from app.llm.base import LLMError, LLMProvider
from app.llm.gemini import GeminiProvider
from app.llm.groq import GroqProvider
from app.llm.schemas import (LLMAttempt, LLMRequest, LLMResult, LLMStreamEvent, StreamProvider, StreamDelta, StreamDone)

logger = logging.getLogger("opspilot.llm")


class LLMRouter:
    def __init__(
        self,
        primary: LLMProvider,
        fallback: LLMProvider | None = None,
        *,
        total_timeout_seconds: float = 30,
        primary_timeout_seconds: float | None = None,
    ):
        if not math.isfinite(total_timeout_seconds) or total_timeout_seconds <= 0:
            raise LLMError("configuration")
        if fallback and fallback.name == primary.name:
            raise LLMError("configuration")
        if primary_timeout_seconds is None:
            primary_timeout_seconds = min(15, total_timeout_seconds / 2) if fallback else total_timeout_seconds
        if not math.isfinite(primary_timeout_seconds) or primary_timeout_seconds <= 0:
            raise LLMError("configuration")
        if fallback and primary_timeout_seconds >= total_timeout_seconds:
            raise LLMError("configuration")
        self.primary = primary
        self.fallback = fallback
        self.total_timeout_seconds = total_timeout_seconds
        self.primary_timeout_seconds = primary_timeout_seconds if fallback else total_timeout_seconds

    async def generate(self, request: LLMRequest) -> LLMResult:
        started = time.perf_counter()
        deadline = started + self.total_timeout_seconds
        attempts: list[LLMAttempt] = []
        providers = [self.primary] + ([self.fallback] if self.fallback else [])

        for index, provider in enumerate(providers):
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                raise LLMError("timeout", attempts=tuple(attempts))
            budget = min(remaining, self.primary_timeout_seconds) if index == 0 else remaining
            attempt_started = time.perf_counter()
            failure = None
            result = None
            try:
                async with asyncio.timeout(budget):
                    result = await provider.generate(request, timeout_seconds=budget)
                if not result.answer.strip():
                    raise LLMError("empty_response")
            except TimeoutError:
                failure = LLMError("timeout")
            except LLMError as exc:
                failure = exc
            except Exception as exc:
                # Do not log provider exception bodies, URLs, prompts or secrets.
                # CancelledError is deliberately not caught.
                logger.warning("llm unexpected provider=%s error_type=%s", provider.name, type(exc).__name__)
                failure = LLMError("unexpected")

            attempt = LLMAttempt(
                provider=provider.name,
                model=provider.model,
                outcome=failure.kind if failure else "success",
                latency_ms=round((time.perf_counter() - attempt_started) * 1000),
                upstream_status=failure.upstream_status if failure else None,
            )
            attempts.append(attempt)
            logger.info(
                "llm provider=%s model=%s attempt=%d outcome=%s latency_ms=%d upstream_status=%s",
                attempt.provider, attempt.model, index + 1, attempt.outcome,
                attempt.latency_ms, attempt.upstream_status,
            )
            if failure is None:
                return LLMResult(
                    **result.model_dump(),
                    provider=provider.name,
                    model=provider.model,
                    latency_ms=round((time.perf_counter() - started) * 1000),
                    fallback_used=index > 0,
                    attempts=attempts,
                )
            if not failure.transient or index == len(providers) - 1:
                raise LLMError(
                    failure.kind,
                    upstream_status=failure.upstream_status,
                    attempts=tuple(attempts),
                ) from None

        raise LLMError("unexpected", attempts=tuple(attempts))


    async def stream(self, request: LLMRequest) -> AsyncIterator[LLMStreamEvent]:
        """Stream visible text; fail over only before any visible text is emitted."""
        started = time.perf_counter()
        deadline = started + self.total_timeout_seconds
        attempts: list[LLMAttempt] = []
        providers = [self.primary] + ([self.fallback] if self.fallback else [])

        for index, provider in enumerate(providers):
            attempt_started = time.perf_counter()
            remaining = deadline - attempt_started
            if remaining <= 0:
                raise LLMError("timeout", attempts=tuple(attempts))
            budget = min(remaining, self.primary_timeout_seconds) if index == 0 else remaining
            attempt_deadline = attempt_started + budget
            emitted = False
            parts: list[str] = []
            first_token_ms = 0
            usage = None
            finish_reason = None
            failure = None
            try:
                # Bound each read with the remaining wall-clock budget. Do NOT
                # keep a timeout context open across an async generator yield.
                async with aclosing(provider.stream(request, timeout_seconds=budget)) as chunks:
                    while True:
                        remaining = attempt_deadline - time.perf_counter()
                        if remaining <= 0:
                            raise TimeoutError
                        try:
                            async with asyncio.timeout(remaining):
                                chunk = await anext(chunks)
                        except StopAsyncIteration:
                            break
                        if chunk.usage is not None:
                            usage = chunk.usage
                        if chunk.finish_reason is not None:
                            finish_reason = chunk.finish_reason
                        if not chunk.delta:
                            continue
                        parts.append(chunk.delta)
                        if not emitted:
                            first = "".join(parts)
                            if not first.strip():
                                continue
                            emitted = True
                            first_token_ms = round((time.perf_counter() - started) * 1000)
                            yield StreamProvider(provider=provider.name, model=provider.model, fallback_used=index > 0)
                            yield StreamDelta(text=first)
                        else:
                            yield StreamDelta(text=chunk.delta)
                if not emitted:
                    raise LLMError("empty_response")
                if not finish_reason:
                    raise LLMError("unavailable")
            except TimeoutError:
                failure = LLMError("timeout")
            except LLMError as exc:
                failure = exc
            except Exception as exc:
                logger.warning("llm stream unexpected provider=%s error_type=%s", provider.name, type(exc).__name__)
                failure = LLMError("unexpected")

            attempt = LLMAttempt(
                provider=provider.name, model=provider.model,
                outcome=failure.kind if failure else "success",
                latency_ms=round((time.perf_counter() - attempt_started) * 1000),
                upstream_status=failure.upstream_status if failure else None,
            )
            attempts.append(attempt)
            logger.info(
                "llm stream provider=%s model=%s attempt=%d outcome=%s latency_ms=%d first_token_ms=%s",
                provider.name, provider.model, index + 1, attempt.outcome,
                attempt.latency_ms, first_token_ms if emitted else None,
            )
            if failure is None:
                yield StreamDone(
                    first_token_ms=first_token_ms,
                    result=LLMResult(
                        answer="".join(parts), usage=usage, finish_reason=finish_reason,
                        provider=provider.name, model=provider.model,
                        latency_ms=round((time.perf_counter() - started) * 1000),
                        fallback_used=index > 0, attempts=attempts,
                    ),
                )
                return
            # Never combine text from two different models or bypass a block.
            if emitted or not failure.transient or index == len(providers) - 1:
                raise LLMError(
                    failure.kind, upstream_status=failure.upstream_status, attempts=tuple(attempts),
                ) from None

        raise LLMError("unexpected", attempts=tuple(attempts))


def _provider(name: str) -> LLMProvider:
    if name == "gemini":
        key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or ""
        model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        return GeminiProvider(key, model)
    if name == "groq":
        return GroqProvider(os.getenv("GROQ_API_KEY", ""), os.getenv("GROQ_MODEL", ""))
    raise LLMError("configuration")


def build_router_from_env() -> LLMRouter:
    """The caller loads .env. Merely setting GROQ_API_KEY does not enable fallback."""
    primary_name = os.getenv("OPSPILOT_LLM_PROVIDER", "gemini").strip().lower()
    fallback_name = os.getenv("OPSPILOT_LLM_FALLBACK_PROVIDER", "").strip().lower()
    try:
        total_timeout = float(os.getenv("OPSPILOT_LLM_TIMEOUT_SECONDS", "30"))
        primary_value = os.getenv("OPSPILOT_LLM_PRIMARY_TIMEOUT_SECONDS", "").strip()
        primary_timeout = float(primary_value) if primary_value else None
    except ValueError:
        raise LLMError("configuration") from None
    # Remain below the current 60-second frontend request timeout.
    if not math.isfinite(total_timeout) or not 1 <= total_timeout <= 50:
        raise LLMError("configuration")
    return LLMRouter(
        _provider(primary_name),
        _provider(fallback_name) if fallback_name else None,
        total_timeout_seconds=total_timeout,
        primary_timeout_seconds=primary_timeout,
    )
