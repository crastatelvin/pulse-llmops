"""OTLP/HTTP protobuf decoding.

Uses the official protobuf definitions (`opentelemetry-proto`) so we accept
exactly what an OTel Collector or SDK exports — no bespoke schema.
"""

from __future__ import annotations

from typing import Any

import logging

log = logging.getLogger("pulse.otlp")
from .mapper import RawSpan

try:  # pragma: no cover - import guard for minimal installs
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
        ExportTraceServiceRequest,
    )
except Exception:  # pragma: no cover
    ExportTraceServiceRequest = None  # type: ignore[assignment]


def _any_value(value: Any) -> Any:
    kind = value.WhichOneof("value")
    if kind is None:
        return None
    raw = getattr(value, kind)
    if kind == "array_value":
        return [_any_value(v) for v in raw.values]
    if kind == "kvlist_value":
        return {kv.key: _any_value(kv.value) for kv in raw.values}
    if kind == "bytes_value":
        return raw.hex()
    return raw


def _attributes(pairs: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for kv in pairs:
        out[kv.key] = _any_value(kv.value)
    return out


def decode(body: bytes) -> tuple[list[RawSpan], list[str]]:
    """Decode an ``ExportTraceServiceRequest``.

    Returns ``(spans, rejected_reasons)``. Malformed protobuf raises; individual
    malformed spans are counted, never fatal.
    """
    if ExportTraceServiceRequest is None:  # pragma: no cover
        raise RuntimeError("opentelemetry-proto is not installed")

    request = ExportTraceServiceRequest()
    request.ParseFromString(body)

    spans: list[RawSpan] = []
    rejected: list[str] = []
    for resource_spans in request.resource_spans:
        resource = _attributes(resource_spans.resource.attributes)
        for scope_spans in resource_spans.scope_spans:
            for span in scope_spans.spans:
                try:
                    status = "unset"
                    code = span.status.code
                    if code == 1:
                        status = "ok"
                    elif code == 2:
                        status = "error"
                    spans.append(
                        RawSpan(
                            trace_id=span.trace_id.hex(),
                            span_id=span.span_id.hex(),
                            parent_span_id=span.parent_span_id.hex() or None,
                            name=span.name or "span",
                            start_ns=int(span.start_time_unix_nano),
                            end_ns=int(span.end_time_unix_nano) or None,
                            attributes=_attributes(span.attributes),
                            resource=resource,
                            status=status,
                            events=[
                                {"name": ev.name, "attributes": _attributes(ev.attributes)}
                                for ev in span.events
                            ],
                        )
                    )
                except Exception as exc:  # pragma: no cover - defensive
                    log.warning("failed to decode span: %s", exc)
                    rejected.append("malformed span")
    return spans, rejected
