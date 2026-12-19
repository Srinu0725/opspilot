"""Per-investigation state and bounded, serializable agent handoffs."""
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

AgentStatus = Literal["completed", "partial", "no_data", "failed", "timeout", "skipped", "fallback"]


class AgentTrace(BaseModel):
    agent: str
    status: AgentStatus
    elapsed_ms: int = Field(ge=0)
    detail: str
    observations: int = Field(default=0, ge=0)


@dataclass
class AgentOutput:
    data: Any
    status: AgentStatus = "completed"
    detail: str = "Completed."
    observations: int = 0


@dataclass
class InvestigationState:
    service: str
    start_time: str | None
    end_time: str | None
    traces: list[AgentTrace] = field(default_factory=list)
    outputs: dict[str, Any] = field(default_factory=dict)

    def export(self) -> list[dict]:
        return [trace.model_dump(mode="json") for trace in self.traces]
