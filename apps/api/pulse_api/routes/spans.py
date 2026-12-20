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
