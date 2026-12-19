"""Provider interface and safe, normalized failure categories."""
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from app.llm.schemas import FailureKind, LLMAttempt, LLMRequest, ProviderName, ProviderResult, ProviderChunk

# Never retry blocked prompts or non-transient configuration/auth/request errors.
TRANSIENT_FAILURES = frozenset({"timeout", "rate_limit", "unavailable"})

SAFE_MESSAGES: dict[FailureKind, str] = {
    "configuration": "LLM provider configuration is incomplete or invalid.",
    "timeout": "The LLM response deadline was exceeded. Retry or use available incident evidence.",
    "rate_limit": "The configured LLM provider has reached its rate limit. Try again later.",
    "unavailable": "The LLM provider is temporarily unavailable.",
    "authentication": "The LLM provider rejected its credentials or permissions.",
    "invalid_request": "The LLM provider rejected the request or configured model.",
    "blocked": "The LLM provider declined to return the requested content.",
    "empty_response": "The LLM provider returned no usable answer.",
    "unexpected": "The LLM provider returned an unexpected error. Check server logs.",
}


class LLMError(Exception):
    def __init__(
        self,
        kind: FailureKind,
        *,
        upstream_status: int | None = None,
        attempts: tuple[LLMAttempt, ...] = (),
    ):
        self.kind = kind
        self.upstream_status = upstream_status
        self.attempts = attempts
        super().__init__(SAFE_MESSAGES[kind])

    @property
    def transient(self) -> bool:
        return self.kind in TRANSIENT_FAILURES


def error_for_status(status: int | None) -> LLMError:
    if status in (408, 504):
        return LLMError("timeout", upstream_status=status)
    if status == 429:
        return LLMError("rate_limit", upstream_status=status)
    if status == 498 or (status is not None and 500 <= status < 600):
        return LLMError("unavailable", upstream_status=status)
    if status in (401, 403):
        return LLMError("authentication", upstream_status=status)
    if status is not None and 400 <= status < 500:
        return LLMError("invalid_request", upstream_status=status)
    return LLMError("unexpected", upstream_status=status)


class LLMProvider(ABC):
    name: ProviderName
    model: str

    @abstractmethod
    async def generate(self, request: LLMRequest, *, timeout_seconds: float) -> ProviderResult:
        """Generate text. The router owns the wall-clock deadline and failover."""
        raise NotImplementedError

    def stream(self, request: LLMRequest, *, timeout_seconds: float) -> AsyncIterator[ProviderChunk]:
        """Yield real provider deltas. Non-streaming adapters must implement this explicitly."""
        raise LLMError("configuration")
