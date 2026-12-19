"""Provider-neutral request, response and tracing models."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ProviderName = Literal["gemini", "groq"]
FailureKind = Literal[
    "configuration", "timeout", "rate_limit", "unavailable",
    "authentication", "invalid_request", "blocked", "empty_response", "unexpected",
]


class LLMRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    prompt: str = Field(min_length=1, max_length=32_000)
    system_instruction: str | None = Field(default=None, max_length=8_000)
    max_output_tokens: int = Field(default=1024, ge=1, le=8192)


class TokenUsage(BaseModel):
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)


class ProviderResult(BaseModel):
    """Result of one successful provider call."""
    answer: str = Field(min_length=1)
    usage: TokenUsage | None = None
    finish_reason: str | None = None


class LLMAttempt(BaseModel):
    provider: ProviderName
    model: str
    outcome: str
    latency_ms: int = Field(ge=0)
    upstream_status: int | None = None


class LLMResult(ProviderResult):
    """Final result; latency includes all provider attempts, not just the winner."""
    provider: ProviderName
    model: str
    latency_ms: int = Field(ge=0)
    fallback_used: bool
    attempts: list[LLMAttempt]


class ProviderChunk(BaseModel):
    """A visible text delta and optional metadata from a streaming provider."""
    delta: str = ""
    usage: TokenUsage | None = None
    finish_reason: str | None = None


class StreamProvider(BaseModel):
    event: Literal["provider"] = "provider"
    provider: ProviderName
    model: str
    fallback_used: bool


class StreamDelta(BaseModel):
    event: Literal["delta"] = "delta"
    text: str


class StreamDone(BaseModel):
    event: Literal["done"] = "done"
    result: LLMResult
    first_token_ms: int = Field(ge=0)


LLMStreamEvent = StreamProvider | StreamDelta | StreamDone
