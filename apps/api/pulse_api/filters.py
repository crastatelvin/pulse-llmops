"""The shared filter DSL used by every list endpoint.

One parser, one shape, so the frontend can move a filter set between spans,
traces and metrics without translation. Unknown keys are ignored rather than
erroring, which keeps shared URLs forward-compatible.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from fastapi import Request

from .errors import bad_request

SORTABLE = {"start_time", "latency_ms", "cost_usd", "input_tokens", "output_tokens", "name"}


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    if raw.lower() in {"now", "today"}:
        return datetime.now(tz=UTC)
    rel = {"15m": 900, "1h": 3600, "6h": 21600, "24h": 86400, "7d": 604800, "30d": 2592000}
    if raw in rel:
        return datetime.now(tz=UTC) - timedelta(seconds=rel[raw])
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise bad_request(f"Invalid timestamp '{value}' (expected ISO-8601)") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass
class SpanFilters:
    start: datetime | None = None
    end: datetime | None = None
    model: str | None = None
    provider: str | None = None
    status: str | None = None
    kind: str | None = None
    session_id: str | None = None
    trace_id: str | None = None
    user_id: str | None = None
    environment: str | None = None
    release: str | None = None
    name: str | None = None
    q: str | None = None
    min_cost: float | None = None
    max_cost: float | None = None
    min_latency: float | None = None
    max_latency: float | None = None
    has_error: bool | None = None
    attr: list[str] = field(default_factory=list)
    sort: str = "-start_time"
    limit: int = 50
    cursor: str | None = None


def _num(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except ValueError as exc:
        raise bad_request(f"Expected a number, got '{value}'") from exc


def _bool(value: str | None) -> bool | None:
    if value in (None, ""):
        return None
    return value.lower() in {"1", "true", "yes", "on"}


def span_filters(request: Request) -> SpanFilters:
    qp = request.query_params
    sort = qp.get("sort", "-start_time")
    if sort.lstrip("-") not in SORTABLE:
        raise bad_request(f"Cannot sort by '{sort}'")
    try:
        limit = min(max(int(qp.get("limit", 50)), 1), 500)
    except ValueError as exc:
        raise bad_request("limit must be an integer") from exc
    return SpanFilters(
        start=parse_dt(qp.get("from")),
        end=parse_dt(qp.get("to")),
        model=qp.get("model"),
        provider=qp.get("provider"),
        status=qp.get("status"),
        kind=qp.get("kind"),
        session_id=qp.get("session_id"),
        trace_id=qp.get("trace_id"),
        user_id=qp.get("user_id"),
        environment=qp.get("environment"),
        release=qp.get("release"),
        name=qp.get("name"),
        q=qp.get("q"),
        min_cost=_num(qp.get("min_cost")),
        max_cost=_num(qp.get("max_cost")),
        min_latency=_num(qp.get("min_latency")),
        max_latency=_num(qp.get("max_latency")),
        has_error=_bool(qp.get("has_error")),
        attr=qp.getlist("attr"),
        sort=sort,
        limit=limit,
        cursor=qp.get("cursor"),
    )
