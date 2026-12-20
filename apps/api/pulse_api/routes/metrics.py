"""Metrics endpoints: summary, timeseries, breakdowns, cost, TTFT."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from ..cost.prices import price_table
from ..deps import Ctx, get_ctx
from ..filters import parse_dt
from ..repo import metrics as metrics_repo
from ..repo.metrics import MetricWindow, choose_interval, default_window

router = APIRouter(prefix="/v1/metrics", tags=["metrics"])

BREAKDOWN_KEYS = {"model", "provider", "kind", "user", "environment", "release", "session"}


def _window(request: Request, ctx: Ctx, hours: int) -> MetricWindow:
    qp = request.query_params
    start = parse_dt(qp.get("from"))
    end = parse_dt(qp.get("to"))
    if start is None or end is None:
        start, end = default_window(hours)
    return MetricWindow(
        project_id=ctx.project_id,
        start=start,
        end=end,
        model=qp.get("model") or None,
        provider=qp.get("provider") or None,
        environment=qp.get("environment") or None,
        status=qp.get("status") or None,
    )


@router.get("/summary")
async def summary(
    request: Request, ctx: Ctx = Depends(get_ctx), hours: int = Query(24, ge=1, le=24 * 90)
) -> dict:
    ctx.principal.require("read")
    window = _window(request, ctx, hours)
    use_rollups = metrics_repo.should_use_rollups(window, ctx.settings.rollup_threshold_hours)
    data = await metrics_repo.summary(ctx.db, ctx.project_id, window, use_rollups=use_rollups)
    data["errors"] = await metrics_repo.recent_errors(ctx.db, ctx.project_id, limit=5)
    data["window"] = {"from": window.start.isoformat(), "to": window.end.isoformat()}
    return data


@router.get("/timeseries")
async def timeseries(
    request: Request,
    ctx: Ctx = Depends(get_ctx),
    hours: int = Query(24, ge=1, le=24 * 90),
    interval: str | None = Query(None),
) -> dict:
    ctx.principal.require("read")
    window = _window(request, ctx, hours)
    unit, step_s = choose_interval(window.start, window.end, interval)
    use_rollups = metrics_repo.should_use_rollups(window, ctx.settings.rollup_threshold_hours)
    rows = await metrics_repo.timeseries(
        ctx.db, ctx.project_id, window, unit, step_s, use_rollups=use_rollups
    )
    return {
        "interval": unit,
        "step_seconds": step_s,
        "points": rows,
        "source": "rollups" if use_rollups else "spans",
        "approximate_percentiles": use_rollups,
    }


@router.get("/breakdown")
async def breakdown(
    request: Request,
    ctx: Ctx = Depends(get_ctx),
    hours: int = Query(24, ge=1, le=24 * 90),
    by: str = Query("model"),
    limit: int = Query(25, ge=1, le=200),
) -> dict:
    ctx.principal.require("read")
    if by not in BREAKDOWN_KEYS:
        by = "model"
    window = _window(request, ctx, hours)
    use_rollups = metrics_repo.should_use_rollups(window, ctx.settings.rollup_threshold_hours)
    items = await metrics_repo.breakdown(
        ctx.db, ctx.project_id, window, by, limit, use_rollups=use_rollups
    )
    return {"by": by, "items": items, "approximate_percentiles": use_rollups}


@router.get("/cost-pareto")
async def cost_pareto(
    request: Request, ctx: Ctx = Depends(get_ctx), hours: int = Query(24 * 7, ge=1, le=24 * 90)
) -> dict:
    ctx.principal.require("read")
    return await metrics_repo.cost_pareto(ctx.db, ctx.project_id, _window(request, ctx, hours))


@router.get("/ttft")
async def ttft(
    request: Request, ctx: Ctx = Depends(get_ctx), hours: int = Query(24, ge=1, le=24 * 90)
) -> dict:
    ctx.principal.require("read")
    window = _window(request, ctx, hours)
    unit, step_s = choose_interval(window.start, window.end, "1h")
    rows = await metrics_repo.timeseries(ctx.db, ctx.project_id, window, unit, step_s)
    return {"points": [{"bucket": r["bucket"], "ttft_p95_ms": r["ttft_p95_ms"]} for r in rows]}


@router.get("/prices")
async def prices(ctx: Ctx = Depends(get_ctx)) -> dict:
    """The price table the cost engine actually uses — shown in the UI."""
    ctx.principal.require("read")
    return {"per_million_tokens": price_table()}

@router.post("/rollups/refresh")
async def refresh_rollups(
    ctx: Ctx = Depends(get_ctx), minutes: int = Query(180, ge=1, le=60 * 24 * 14)
) -> dict:
    """Recompute the trailing minute rollups now (the worker also does this)."""
    ctx.principal.require("write")
    from ..rollups import refresh_recent

    result = await refresh_recent(ctx.db, ctx.settings, minutes)
    return {**result.as_dict(), "threshold_hours": ctx.settings.rollup_threshold_hours}
