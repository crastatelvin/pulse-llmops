"""Trace and session endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ..deps import Ctx, get_ctx
from ..errors import not_found
from ..filters import SpanFilters, span_filters
from ..repo import spans as spans_repo

router = APIRouter(prefix="/v1", tags=["traces"])


@router.get("/traces")
async def list_traces(
    filters: SpanFilters = Depends(span_filters),
    ctx: Ctx = Depends(get_ctx),
) -> dict:
    ctx.principal.require("read")
    return await spans_repo.list_traces(
        ctx.db, ctx.project_id, filters, limit=filters.limit, cursor=filters.cursor
    )


@router.get("/traces/{trace_id}")
async def get_trace(trace_id: str, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    trace = await spans_repo.get_trace(ctx.db, ctx.project_id, trace_id)
    if not trace:
        raise not_found("Trace")
    spans = await spans_repo.get_trace_spans(ctx.db, ctx.project_id, trace_id)
    return {"trace": trace, "spans": spans}


@router.get("/traces/{trace_id}/spans")
async def trace_spans(trace_id: str, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    return {"items": await spans_repo.get_trace_spans(ctx.db, ctx.project_id, trace_id)}


@router.get("/sessions")
async def list_sessions(
    filters: SpanFilters = Depends(span_filters),
    ctx: Ctx = Depends(get_ctx),
) -> dict:
    ctx.principal.require("read")
    return await spans_repo.list_sessions(ctx.db, ctx.project_id, filters, limit=filters.limit)


@router.get("/sessions/{session_id}")
async def get_session(
    session_id: str,
    ctx: Ctx = Depends(get_ctx),
    limit: int = Query(100, ge=1, le=500),
) -> dict:
    ctx.principal.require("read")
    session = await spans_repo.get_session(ctx.db, ctx.project_id, session_id)
    if not session:
        raise not_found("Session")
    traces = await ctx.db.fetch(
        """SELECT trace_id::text AS trace_id, root_name, started_at, ended_at, span_count,
                  error_count, total_cost_usd::float8 AS total_cost_usd, total_tokens
           FROM traces WHERE project_id = %s::uuid AND session_id = %s
           ORDER BY started_at ASC LIMIT %s""",
        (ctx.project_id, session_id, limit),
    )
    return {"session": session, "traces": traces}
