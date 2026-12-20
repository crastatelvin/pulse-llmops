"""The in-flight span record shared by the mapper, the pipeline and the repos."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class SpanRecord:
    """One span ready for persistence (already mapped, costed, redacted)."""

    project_id: str
    trace_id: str
    span_id: str
    name: str = "span"
    kind: str = "other"
    status: str = "unset"
    start_time: Any = None
    end_time: Any = None
    latency_ms: int | None = None
    provider: str | None = None
    model: str | None = None
    operation: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    reported_cost_usd: float | None = None
    ttft_ms: int | None = None
    user_id: str | None = None
    session_id: str | None = None
    conversation_id: str | None = None
    environment: str | None = None
    release: str | None = None
    input_hash: bytes | None = None
    error_type: str | None = None
    error_message: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    payload: dict[str, Any] | None = None
    parent_span_id: str | None = None

    def identity(self) -> tuple:
        return (self.project_id, self.trace_id, self.span_id, self.start_time)
