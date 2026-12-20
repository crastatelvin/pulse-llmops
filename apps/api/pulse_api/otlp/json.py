"""OTLP/HTTP JSON decoding (same shape as the protobuf mapping, camelCase)."""

from __future__ import annotations

from typing import Any

import orjson

from .mapper import RawSpan


def _any_value(value: dict[str, Any] | None) -> Any:
    if not value:
        return None
    if "stringValue" in value:
        return value["stringValue"]
    if "intValue" in value:
        return int(value["intValue"])
    if "doubleValue" in value:
        return float(value["doubleValue"])
    if "boolValue" in value:
        return bool(value["boolValue"])
    if "bytesValue" in value:
        return value["bytesValue"]
    if "arrayValue" in value:
        return [_any_value(v) for v in value["arrayValue"].get("values", [])]
    if "kvlistValue" in value:
        return {
            kv.get("key"): _any_value(kv.get("value"))
            for kv in value["kvlistValue"].get("values", [])
        }
    return None


def _attributes(pairs: list[dict[str, Any]] | None) -> dict[str, Any]:
    return {kv.get("key", ""): _any_value(kv.get("value")) for kv in pairs or []}


def _status(span: dict[str, Any]) -> str:
    code = (span.get("status") or {}).get("code", "STATUS_CODE_UNSET")
    mapping = {
        "STATUS_CODE_OK": "ok",
        "STATUS_CODE_ERROR": "error",
        "STATUS_CODE_UNSET": "unset",
        1: "ok",
        2: "error",
        0: "unset",
    }
    return mapping.get(code, "unset")


def decode(body: bytes) -> tuple[list[RawSpan], list[str]]:
    payload = orjson.loads(body)
    spans: list[RawSpan] = []
    rejected: list[str] = []
    for resource_spans in payload.get("resourceSpans", []) or payload.get("resource_spans", []):
        resource = _attributes(
            (resource_spans.get("resource") or {}).get("attributes")
        )
        scope_key = "scopeSpans" if "scopeSpans" in resource_spans else "scope_spans"
        for scope_spans in resource_spans.get(scope_key, []) or []:
            for span in scope_spans.get("spans", []) or []:
                try:
                    spans.append(
                        RawSpan(
                            trace_id=str(span.get("traceId") or span.get("trace_id") or ""),
                            span_id=str(span.get("spanId") or span.get("span_id") or ""),
                            parent_span_id=str(
                                span.get("parentSpanId") or span.get("parent_span_id") or ""
                            )
                            or None,
                            name=str(span.get("name") or "span"),
                            start_ns=int(span.get("startTimeUnixNano") or 0),
                            end_ns=int(span.get("endTimeUnixNano") or 0) or None,
                            attributes=_attributes(span.get("attributes")),
                            resource=resource,
                            status=_status(span),
                            events=[
                                {
                                    "name": ev.get("name"),
                                    "attributes": _attributes(ev.get("attributes")),
                                }
                                for ev in span.get("events", []) or []
                            ],
                        )
                    )
                except Exception:
                    rejected.append("malformed span")
    return spans, rejected
