"""Span query endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from ..deps import Ctx, get_ctx
from ..errors import not_found
from ..filters import SpanFilters, span_filters
from ..repo import spans as spans_repo

router = APIRouter(prefix="/v1", tags=["spans"])


@router.get("/spans")
async def list_spans(
    filters: SpanFilters = Depends(span_filters), ctx: Ctx = Depends(get_ctx)
) -> dict:
    ctx.principal.require("read")
    return await spans_repo.search_spans(
        ctx.db, ctx.project_id, filters, limit=filters.limit, cursor=filters.cursor, sort=filters.sort
    )


@router.post("/spans/search")
async def search_spans(
    filters: SpanFilters = Depends(span_filters), ctx: Ctx = Depends(get_ctx)
) -> dict:
    """Same query surface as ``GET /v1/spans`` (POST for very long filter sets)."""
    ctx.principal.require("read")
    return await spans_repo.search_spans(
        ctx.db, ctx.project_id, filters, limit=filters.limit, cursor=filters.cursor, sort=filters.sort
    )


@router.get("/spans/{span_id}")
async def get_span(span_id: str, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    span = await spans_repo.get_span(ctx.db, ctx.project_id, span_id)
    if not span:
        raise not_found("Span")
    return span


@router.get("/spans/{span_id}/payload")
async def get_payload(span_id: str, ctx: Ctx = Depends(get_ctx)) -> dict:
    """Content captured for this span.

    Returns 200 with ``captured: false`` when nothing was stored — either the
    project's capture policy is ``none``/``metadata`` or the span simply had no
    content. A 404 here would claim the span does not exist, which it does.
    """
    ctx.principal.require("read")
    payload = await spans_repo.get_span_payload(ctx.db, ctx.project_id, span_id)
    if payload is None:
        return {"captured": False, "input": None, "output": None, "tool_args": None,
                "tool_result": None, "redacted": False}
    return {**payload, "captured": True}


@router.get("/spans/{span_id}/scores")
async def get_scores(span_id: str, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    rows = await ctx.db.fetch(
        """SELECT s.id, s.value::float8 AS value, s.label, s.explanation, s.source,
                  s.created_at, e.name AS evaluator, s.judge_span_id
           FROM scores s LEFT JOIN evaluators e ON e.id = s.evaluator_id
           WHERE s.project_id = %s::uuid AND s.span_id = %s
           ORDER BY s.id DESC LIMIT 50""",
        (ctx.project_id, span_id),
    )
    return {"items": rows}


@router.get("/retention")
async def retention_status(ctx: Ctx = Depends(get_ctx)) -> dict:
    """Partitions, their age, and what is queued for export."""
    ctx.principal.require("read")
    from ..retention import cold_partitions, list_partitions

    partitions = await list_partitions(ctx.db)
    project = await ctx.db.fetchone(
        "SELECT retention_days FROM projects WHERE id = %s::uuid", (ctx.project_id,)
    )
    retention = int((project or {}).get("retention_days") or ctx.settings.retention_days_default)
    cold = {p.name for p in cold_partitions(partitions, retention)}
    return {
        "retention_days": retention,
        "export_dir": ctx.settings.export_dir,
        "drop_after_export": ctx.settings.drop_after_export,
        "partitions": [
            {
                "name": p.name,
                "day": p.day.isoformat() if p.day else None,
                "rows": p.rows,
                "bytes": p.size_bytes,
                "cold": p.name in cold,
            }
            for p in partitions
        ],
    }


@router.post("/retention/run")
async def retention_run(ctx: Ctx = Depends(get_ctx)) -> dict:
    """Export expired partitions, verify them, then drop them."""
    ctx.principal.require("admin")
    from ..retention import run_retention

    results = await run_retention(ctx.db, ctx.settings)
    return {
        "exported": [r.as_dict() for r in results],
        "count": len(results),
        "dropped": sum(1 for r in results if r.dropped),
        "failed": sum(1 for r in results if r.error),
    }


@router.get("/facets")
async def facets(
    ctx: Ctx = Depends(get_ctx),
    hours: int = Query(24, ge=1, le=24 * 30),
) -> dict[str, Any]:
    """Filter options with counts, for the explorer's facet sidebar."""
    ctx.principal.require("read")
    rows = await ctx.db.fetch(
        """SELECT 'model' AS facet, coalesce(model,'(none)') AS value, count(*) AS n
           FROM spans WHERE project_id = %s::uuid AND start_time > now() - (%s || ' hours')::interval
           GROUP BY 1,2
           UNION ALL
           SELECT 'provider', coalesce(provider,'(none)'), count(*)
           FROM spans WHERE project_id = %s::uuid AND start_time > now() - (%s || ' hours')::interval
           GROUP BY 1,2
           UNION ALL
           SELECT 'kind', kind, count(*)
           FROM spans WHERE project_id = %s::uuid AND start_time > now() - (%s || ' hours')::interval
           GROUP BY 1,2
           UNION ALL
           SELECT 'status', status, count(*)
           FROM spans WHERE project_id = %s::uuid AND start_time > now() - (%s || ' hours')::interval
           GROUP BY 1,2
           ORDER BY 1, 3 DESC""",
        (ctx.project_id, hours, ctx.project_id, hours, ctx.project_id, hours, ctx.project_id, hours),
    )
    out: dict[str, list[dict]] = {}
    for row in rows:
        out.setdefault(row["facet"], []).append({"value": row["value"], "count": row["n"]})
    return out
