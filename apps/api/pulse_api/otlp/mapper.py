"""OTLP → span mapping.

The single place where telemetry naming lives. It accepts:

* OpenTelemetry GenAI semconv **v0.1.0** (``gen_ai.usage.input_tokens`` …)
* the **pre-v1.42 legacy** names (``gen_ai.usage.prompt_tokens``, ``gen_ai.system`` …)
* **OpenInference** names (``llm.token_count.prompt``, ``input.value`` …) because
  Arize-instrumented apps are common in the wild
* plain custom spans from any app

Keeping every alias here means a semconv rename is a one-file change with a test.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ..cost.prices import compute_cost
from ..ingest.redact import redact_payload
from ..records import SpanRecord

SEMCONV_GENAI_VERSION = "0.1.0"
PULSE_ATTR_PREFIXES = ("gen_ai.", "mcp.", "pulse.", "service.", "llm.", "tool.", "agent.")
MAX_ATTRIBUTES = 64
MAX_ATTR_BYTES = 32_768

# --- attribute aliases -----------------------------------------------------
INPUT_TOKENS = (
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.prompt_tokens",           # legacy (<1.42)
    "llm.token_count.prompt",
    "llm.usage.prompt_tokens",
    "pulse.input_tokens",
    "usage.prompt_tokens",
)
OUTPUT_TOKENS = (
    "gen_ai.usage.output_tokens",
    "gen_ai.usage.completion_tokens",       # legacy
    "llm.token_count.completion",
    "llm.usage.completion_tokens",
    "pulse.output_tokens",
    "usage.completion_tokens",
)
CACHE_READ = (
    "gen_ai.usage.cache_read.input_tokens",
    "gen_ai.usage.cached_tokens",
    "llm.token_count.prompt_details.cache_read",
)
CACHE_WRITE = (
    "gen_ai.usage.cache_write.input_tokens",
    "gen_ai.usage.cache_creation.input_tokens",  # legacy
    "llm.token_count.prompt_details.cache_write",
)
MODEL = ("gen_ai.request.model", "gen_ai.response.model", "llm.model_name", "pulse.model", "model")
PROVIDER = ("gen_ai.provider.name", "gen_ai.system", "llm.provider", "pulse.provider", "provider")
OPERATION = ("gen_ai.operation.name", "llm.operation", "pulse.operation")
TTFT = ("gen_ai.server.time_to_first_token", "pulse.ttft_ms", "llm.time_to_first_token")
USER_ID = ("user.id", "enduser.id", "pulse.user_id", "llm.user")
SESSION_ID = ("session.id", "pulse.session_id", "llm.session_id")
CONVERSATION_ID = ("gen_ai.conversation.id", "conversation.id")
INPUT_PAYLOAD = (
    "gen_ai.input.messages",
    "gen_ai.prompt",
    "llm.input_messages",
    "input.value",
    "pulse.input",
)
OUTPUT_PAYLOAD = (
    "gen_ai.output.messages",
    "gen_ai.completion",
    "llm.output_messages",
    "output.value",
    "pulse.output",
)
TOOL_NAME = ("gen_ai.tool.name", "tool.name", "mcp.tool.name")
TOOL_ARGS = ("gen_ai.tool.call.arguments", "tool.parameters", "input.value")
TOOL_RESULT = ("gen_ai.tool.call.result", "tool.output.value", "output.value")

OPERATION_KINDS = {
    "chat": "llm",
    "text_completion": "llm",
    "generate_content": "llm",
    "completion": "llm",
    "embeddings": "embedding",
    "execute_tool": "tool",
    "invoke_agent": "agent",
    "create_agent": "agent",
    "invoke_workflow": "agent",
    "plan": "plan",
    "retrieval": "retrieval",
}


@dataclass
class RawSpan:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    start_ns: int
    end_ns: int | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    resource: dict[str, Any] = field(default_factory=dict)
    status: str = "unset"
    events: list[dict[str, Any]] = field(default_factory=list)


def _first(attrs: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in attrs and attrs[key] not in (None, ""):
            return attrs[key]
    return None


def _as_int(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return 0
    return 0


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def to_uuid(value: str | None) -> str:
    """Normalise any trace id representation to a uuid string (stable)."""
    if not value:
        return str(uuid.uuid4())
    cleaned = value.strip().lower().replace("0x", "")
    if len(cleaned) == 32 and all(c in "0123456789abcdef" for c in cleaned):
        return str(uuid.UUID(cleaned))
    return str(uuid.uuid5(uuid.NAMESPACE_URL, cleaned))


def ns_to_dt(ns: int | None) -> datetime | None:
    if not ns:
        return None
    return datetime.fromtimestamp(ns / 1_000_000_000, tz=UTC)


def infer_kind(attrs: dict[str, Any], name: str) -> str:
    op = _first(attrs, OPERATION)
    if isinstance(op, str) and op.lower() in OPERATION_KINDS:
        return OPERATION_KINDS[op.lower()]
    haystack = f"{name} {op or ''}".lower()
    for token, kind in OPERATION_KINDS.items():
        if token in haystack:
            return kind
    if _first(attrs, TOOL_NAME) is not None:
        return "tool"
    if _first(attrs, MODEL) is not None:
        return "llm"
    if "mcp." in " ".join(attrs.keys()):
        return "tool"
    if "retriev" in haystack or "search" in haystack:
        return "retrieval"
    return "other"


def project_attributes(attrs: dict[str, Any]) -> dict[str, Any]:
    """Keep a bounded, useful subset of attributes for filtering and the UI."""
    out: dict[str, Any] = {}
    used = 0
    for key, value in attrs.items():
        if not key.startswith(PULSE_ATTR_PREFIXES):
            continue
        if isinstance(value, (dict, list)):
            rendered = str(value)[:512]
        elif isinstance(value, bytes):
            rendered = value.hex()[:512]
        else:
            rendered = value if isinstance(value, (int, float, bool)) else str(value)[:512]
        size = len(str(rendered))
        if used + size > MAX_ATTR_BYTES or len(out) >= MAX_ATTRIBUTES:
            break
        out[key] = rendered
        used += size
    return out


def map_span(
    raw: RawSpan,
    *,
    project_id: str,
    capture_mode: str = "full",
    pii_policy: str = "redact",
) -> SpanRecord | None:
    """Map one OTLP span to a :class:`SpanRecord`. Returns ``None`` if unusable."""
    attrs = raw.attributes or {}
    res = raw.resource or {}
    start = ns_to_dt(raw.start_ns) or datetime.now(tz=UTC)
    end = ns_to_dt(raw.end_ns)
    latency_ms = None
    if end is not None and raw.start_ns:
        latency_ms = max(0, int((raw.end_ns - raw.start_ns) / 1_000_000))

    kind = infer_kind(attrs, raw.name)
    model = _first(attrs, MODEL)
    provider = _first(attrs, PROVIDER)
    input_tokens = _as_int(_first(attrs, INPUT_TOKENS))
    output_tokens = _as_int(_first(attrs, OUTPUT_TOKENS))
    cache_read = _as_int(_first(attrs, CACHE_READ))
    cache_write = _as_int(_first(attrs, CACHE_WRITE))

    cost, known = compute_cost(
        str(provider) if provider else None,
        str(model) if model else None,
        input_tokens,
        output_tokens,
        cache_read,
        cache_write,
    )

    status = raw.status if raw.status in ("ok", "error", "unset") else "unset"
    error_type = attrs.get("error.type")
    error_message = attrs.get("error.message") or attrs.get("exception.message")
    if error_type or error_message:
        status = "error"

    ttft = _as_float(_first(attrs, TTFT))

    payload: dict[str, Any] | None = None
    if capture_mode == "full":
        payload = {}
        if (value := _first(attrs, INPUT_PAYLOAD)) is not None:
            payload["input"] = value
        if (value := _first(attrs, OUTPUT_PAYLOAD)) is not None:
            payload["output"] = value
        if kind == "tool":
            if (value := _first(attrs, TOOL_ARGS)) is not None:
                payload.setdefault("tool_args", value)
            if (value := _first(attrs, TOOL_RESULT)) is not None:
                payload.setdefault("tool_result", value)
        if raw.events:
            payload["events"] = raw.events[:32]
        payload, hits = redact_payload(payload, pii_policy)
        if payload is not None and hits:
            payload["_redaction"] = hits
        elif payload == {}:
            payload = None
    elif capture_mode == "metadata":
        payload = {"_capture": "metadata"}

    kept = project_attributes(attrs)
    if model and "gen_ai.request.model" not in kept:
        kept["gen_ai.request.model"] = str(model)
    if provider and "gen_ai.provider.name" not in kept:
        kept["gen_ai.provider.name"] = str(provider)
    if not known and model:
        kept["pulse.cost.estimated"] = "unknown_price"

    key_material = f"{raw.trace_id}|{raw.span_id}|{raw.start_ns}".encode()
    return SpanRecord(
        project_id=project_id,
        trace_id=to_uuid(raw.trace_id),
        span_id=(raw.span_id or hashlib.sha256(key_material).hexdigest()[:16])[:64],
        parent_span_id=(raw.parent_span_id or None),
        name=(raw.name or "span")[:200],
        kind=kind,
        status=status,
        start_time=start,
        end_time=end,
        latency_ms=latency_ms,
        provider=str(provider)[:100] if provider else None,
        model=str(model)[:120] if model else None,
        operation=str(_first(attrs, OPERATION))[:100] if _first(attrs, OPERATION) else None,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        cost_usd=float(cost),
        ttft_ms=int(ttft) if ttft is not None else None,
        user_id=str(_first(attrs, USER_ID))[:200] if _first(attrs, USER_ID) else None,
        session_id=str(_first(attrs, SESSION_ID))[:200] if _first(attrs, SESSION_ID) else None,
        conversation_id=(
            str(_first(attrs, CONVERSATION_ID))[:200] if _first(attrs, CONVERSATION_ID) else None
        ),
        environment=str(
            res.get("deployment.environment.name")
            or res.get("deployment.environment")
            or attrs.get("pulse.environment")
            or ""
        )[:80]
        or None,
        release=str(res.get("service.version") or "")[:80] or None,
        input_hash=hashlib.sha256(key_material).digest(),
        error_type=str(error_type)[:120] if error_type else None,
        error_message=str(error_message)[:1000] if error_message else None,
        attributes=kept,
        payload=payload,
    )
