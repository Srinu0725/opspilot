"""Google Gen AI adapter. One SDK attempt, with transport and router deadlines."""
from collections.abc import AsyncIterator
from contextlib import aclosing

import httpx
from google import genai
from google.genai import errors, types

from app.llm.base import LLMError, LLMProvider, error_for_status
from app.llm.schemas import LLMRequest, ProviderResult, TokenUsage, ProviderChunk


def _enum_value(value) -> str | None:
    return str(getattr(value, "value", value)) if value is not None else None


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str):
        if not api_key.strip() or not model.strip():
            raise LLMError("configuration")
        self._api_key = api_key.strip()
        self.model = model.strip()

    async def generate(self, request: LLMRequest, *, timeout_seconds: float) -> ProviderResult:
        try:
            async with genai.Client(
                api_key=self._api_key,
                http_options=types.HttpOptions(
                    timeout=max(1, int(timeout_seconds * 1000)),
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            ).aio as client:
                response = await client.models.generate_content(
                    model=self.model,
                    contents=request.prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=request.system_instruction,
                        max_output_tokens=request.max_output_tokens,
                    ),
                )
                candidates = getattr(response, "candidates", None) or []
                reason = _enum_value(getattr(candidates[0], "finish_reason", None)) if candidates else None
                feedback = getattr(response, "prompt_feedback", None)
                block_reason = _enum_value(getattr(feedback, "block_reason", None))
                if (block_reason and block_reason != "BLOCK_REASON_UNSPECIFIED") or reason in {
                    "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT",
                    "SPII", "IMAGE_SAFETY", "MODEL_ARMOR",
                }:
                    raise LLMError("blocked")
                answer = (response.text or "").strip()
                if not answer:
                    raise LLMError("empty_response")
                metadata = getattr(response, "usage_metadata", None)
                usage = None if metadata is None else TokenUsage(
                    prompt_tokens=getattr(metadata, "prompt_token_count", None),
                    # Output token count may exclude internal reasoning tokens.
                    completion_tokens=getattr(metadata, "candidates_token_count", None),
                    total_tokens=getattr(metadata, "total_token_count", None),
                )
                return ProviderResult(answer=answer, usage=usage, finish_reason=reason)
        except errors.APIError as exc:
            raise error_for_status(getattr(exc, "code", None)) from None
        except (TimeoutError, httpx.TimeoutException):
            raise LLMError("timeout") from None
        except httpx.TransportError:
            raise LLMError("unavailable") from None

    async def stream(self, request: LLMRequest, *, timeout_seconds: float) -> AsyncIterator[ProviderChunk]:
        try:
            async with genai.Client(
                api_key=self._api_key,
                http_options=types.HttpOptions(
                    timeout=max(1, int(timeout_seconds * 1000)),
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            ).aio as client:
                chunks = await client.models.generate_content_stream(
                    model=self.model,
                    contents=request.prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=request.system_instruction,
                        max_output_tokens=request.max_output_tokens,
                    ),
                )
                finish_reason = None
                async with aclosing(chunks) as responses:
                    async for response in responses:
                        candidates = getattr(response, "candidates", None) or []
                        candidate = candidates[0] if candidates else None
                        reason = _enum_value(getattr(candidate, "finish_reason", None))
                        feedback = getattr(response, "prompt_feedback", None)
                        block_reason = _enum_value(getattr(feedback, "block_reason", None))
                        if (block_reason and block_reason != "BLOCK_REASON_UNSPECIFIED") or reason in {
                            "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT",
                            "SPII", "IMAGE_SAFETY", "MODEL_ARMOR",
                        }:
                            raise LLMError("blocked")
                        if reason and reason != "FINISH_REASON_UNSPECIFIED":
                            finish_reason = reason
                        # Only visible text parts; never emit reasoning/thought parts or signatures.
                        content = getattr(candidate, "content", None)
                        parts = getattr(content, "parts", None) or []
                        delta = "".join(
                            part.text for part in parts
                            if isinstance(getattr(part, "text", None), str)
                            and not getattr(part, "thought", False)
                        )
                        meta = getattr(response, "usage_metadata", None)
                        usage = None if meta is None else TokenUsage(
                            prompt_tokens=getattr(meta, "prompt_token_count", None),
                            completion_tokens=getattr(meta, "candidates_token_count", None),
                            total_tokens=getattr(meta, "total_token_count", None),
                        )
                        yield ProviderChunk(delta=delta, usage=usage, finish_reason=finish_reason)
                if not finish_reason:
                    raise LLMError("unavailable")
        except errors.APIError as exc:
            raise error_for_status(getattr(exc, "code", None)) from None
        except (TimeoutError, httpx.TimeoutException):
            raise LLMError("timeout") from None
        except httpx.TransportError:
            raise LLMError("unavailable") from None
