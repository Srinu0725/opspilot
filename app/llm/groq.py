"""Optional Groq adapter using its OpenAI-compatible HTTPS endpoint."""
from collections.abc import AsyncIterator
import json

import httpx

from app.llm.base import LLMError, LLMProvider, error_for_status
from app.llm.schemas import LLMRequest, ProviderResult, TokenUsage, ProviderChunk


class GroqProvider(LLMProvider):
    name = "groq"
    URL = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(self, api_key: str, model: str, *, transport: httpx.AsyncBaseTransport | None = None):
        if not api_key.strip() or not model.strip():
            raise LLMError("configuration")
        self._api_key = api_key.strip()
        self.model = model.strip()
        # Injection point for offline transport-level tests.
        self._transport = transport

    async def generate(self, request: LLMRequest, *, timeout_seconds: float) -> ProviderResult:
        messages = []
        if request.system_instruction:
            messages.append({"role": "system", "content": request.system_instruction})
        messages.append({"role": "user", "content": request.prompt})
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(timeout_seconds),
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                response = await client.post(
                    self.URL,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json={
                        "model": self.model,
                        "messages": messages,
                        "max_completion_tokens": request.max_output_tokens,
                        "stream": False,
                    },
                )
            if not response.is_success:
                raise error_for_status(response.status_code)
            try:
                body = response.json()
                choice = body["choices"][0]
                message = choice["message"]
                reason = choice.get("finish_reason")
                if reason == "content_filter" or message.get("refusal"):
                    raise LLMError("blocked")
                content = message.get("content")
                if not isinstance(content, str) or not content.strip():
                    raise LLMError("empty_response")
                counts = body.get("usage")
                usage = None if counts is None else TokenUsage(
                    prompt_tokens=counts.get("prompt_tokens"),
                    completion_tokens=counts.get("completion_tokens"),
                    total_tokens=counts.get("total_tokens"),
                )
                return ProviderResult(answer=content.strip(), usage=usage, finish_reason=reason)
            except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                raise LLMError("unavailable") from None
        except httpx.TimeoutException:
            raise LLMError("timeout") from None
        except httpx.TransportError:
            raise LLMError("unavailable") from None

    async def stream(self, request: LLMRequest, *, timeout_seconds: float) -> AsyncIterator[ProviderChunk]:
        messages = []
        if request.system_instruction:
            messages.append({"role": "system", "content": request.system_instruction})
        messages.append({"role": "user", "content": request.prompt})
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(timeout_seconds), transport=self._transport, follow_redirects=False,
            ) as client:
                async with client.stream(
                    "POST", self.URL,
                    headers={"Authorization": f"Bearer {self._api_key}", "Accept": "text/event-stream"},
                    json={
                        "model": self.model, "messages": messages,
                        "max_completion_tokens": request.max_output_tokens, "stream": True,
                    },
                ) as response:
                    if not response.is_success:
                        raise error_for_status(response.status_code)
                    if "text/event-stream" not in response.headers.get("content-type", "").lower():
                        raise LLMError("unavailable")
                    data_lines = []
                    finish_reason = None
                    done = False
                    async for line in response.aiter_lines():
                        if line.startswith("data:"):
                            value = line[5:]
                            data_lines.append(value[1:] if value.startswith(" ") else value)
                            if sum(map(len, data_lines)) > 1_000_000:
                                raise LLMError("unavailable")
                            continue
                        if line or not data_lines:
                            continue
                        payload = "\n".join(data_lines)
                        data_lines.clear()
                        if payload == "[DONE]":
                            done = True
                            break
                        try:
                            body = json.loads(payload)
                            if body.get("error"):
                                raise LLMError("unavailable")
                            choices = body.get("choices") or []
                            choice = choices[0] if choices else {}
                            message = choice.get("delta") or {}
                            reason = choice.get("finish_reason")
                            if reason:
                                finish_reason = reason
                            if reason == "content_filter" or message.get("refusal"):
                                raise LLMError("blocked")
                            delta = message.get("content") or ""
                            if not isinstance(delta, str):
                                raise LLMError("unavailable")
                            counts = body.get("usage") or (body.get("x_groq") or {}).get("usage")
                            usage = None if counts is None else TokenUsage(
                                prompt_tokens=counts.get("prompt_tokens"),
                                completion_tokens=counts.get("completion_tokens"),
                                total_tokens=counts.get("total_tokens"),
                            )
                        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                            raise LLMError("unavailable") from None
                        yield ProviderChunk(delta=delta, usage=usage, finish_reason=finish_reason)
                    if not done or not finish_reason:
                        raise LLMError("unavailable")
        except httpx.TimeoutException:
            raise LLMError("timeout") from None
        except httpx.TransportError:
            raise LLMError("unavailable") from None
