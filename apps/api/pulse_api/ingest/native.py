"""Native (non-OTLP) span ingestion — the shape our own SDKs send.

Deliberately mirrors the OTLP field names where they exist so users can move
between the two without relearning anything.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from ..cost.prices import compute_cost, estimate_tokens
from ..ingest.redact import redact_payload
from ..otlp.mapper import to_uuid
from ..records import SpanRecord

KINDS = {"llm", "tool", "retrieval", "agent", "plan", "event", "embedding", "other"}


class NativeSpan(BaseModel):
    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    name: str = "span"
    kind: str = "other"
    status: str = "ok"
    start_time: datetime | None = None
    end_time: datetime | None = None
    duration_ms: float | None = None

    provider: str | None = None
    model: str | None = None
    operation: str | None = None

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)
    cost_usd: float | None = None
    ttft_ms: float | None = None

    user_id: str | None = None
    session_id: str | None = None
    conversation_id: str | None = None
    environment: str | None = None
    release: str | None = None

    error_type: str | None = None
    error_message: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    input: Any | None = None
    output: Any | None = None
    tool_args: Any | None = None
    tool_result: Any | None = None


class IngestBatch(BaseModel):
    spans: list[NativeSpan] = Field(min_length=1, max_length=1000)
    sdk: str = ""


def map_native(
    span: NativeSpan,
    *,
    project_id: str,
    capture_mode: str = "full",
    pii_policy: str = "redact",
) -> SpanRecord:
    start = span.start_time or datetime.now(tz=UTC)
    end = span.end_time
    latency_ms = None
    if span.duration_ms is not None:
        latency_ms = int(span.duration_ms)
    elif end is not None:
        latency_ms = max(0, int((end - start).total_seconds() * 1000))

    in_tok = span.input_tokens
    out_tok = span.output_tokens
    if in_tok == 0 and isinstance(span.input, str):
        in_tok = estimate_tokens(span.input)
    if out_tok == 0 and isinstance(span.output, str):
        out_tok = estimate_tokens(span.output)

    cost, known = compute_cost(
        span.provider, span.model, in_tok, out_tok, span.cache_read_tokens, span.cache_write_tokens
    )

    payload: dict[str, Any] | None = None
    if capture_mode == "full":
        candidate = {
            k: v
            for k, v in {
                "input": span.input,
                "output": span.output,
                "tool_args": span.tool_args,
                "tool_result": span.tool_result,
            }.items()
            if v is not None
        }
        if candidate:
            payload, hits = redact_payload(candidate, pii_policy)
            if payload is not None and hits:
                payload["_redaction"] = hits

    attributes = dict(span.attributes)
    if span.model:
        attributes.setdefault("gen_ai.request.model", span.model)
    if span.provider:
        attributes.setdefault("gen_ai.provider.name", span.provider)
    if not known and span.model:
        attributes["pulse.cost.estimated"] = "unknown_price"

    kind = span.kind if span.kind in KINDS else "other"
    key = f"{span.trace_id}|{span.span_id}|{int(start.timestamp() * 1e6)}".encode()

    return SpanRecord(
        project_id=project_id,
        trace_id=to_uuid(span.trace_id),
        span_id=span.span_id[:64],
        parent_span_id=span.parent_span_id,
        name=span.name[:200],
        kind=kind,
        status=span.status if span.status in ("ok", "error", "unset") else "unset",
        start_time=start,
        end_time=end,
        latency_ms=latency_ms,
        provider=span.provider,
        model=span.model,
        operation=span.operation,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=span.cache_read_tokens,
        cache_write_tokens=span.cache_write_tokens,
        cost_usd=float(cost),
        reported_cost_usd=span.cost_usd,
        ttft_ms=int(span.ttft_ms) if span.ttft_ms is not None else None,
        user_id=span.user_id,
        session_id=span.session_id,
        conversation_id=span.conversation_id,
        environment=span.environment,
        release=span.release,
        input_hash=hashlib.sha256(key).digest(),
        error_type=span.error_type,
        error_message=span.error_message,
        attributes=attributes,
        payload=payload,
    )
