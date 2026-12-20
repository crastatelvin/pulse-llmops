"""Alert rules, events, silences and delivery channels."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..alerts.deliver import test_channel
from ..alerts.evaluate import evaluate_project
from ..deps import Ctx, get_ctx
from ..errors import not_found
from ..repo import auth as auth_repo

router = APIRouter(prefix="/v1", tags=["alerts"])

METRICS = ("p95_latency_ms", "error_rate_pct", "cost_usd", "span_count", "ttft_p95_ms")


class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    metric: str = "p95_latency_ms"
    comparator: str = "gt"
    threshold: float = 1000
    window_s: int = Field(default=300, ge=60, le=86400)
    group_by: list[str] = Field(default_factory=list)
    min_count: int = Field(default=1, ge=0)
    cooldown_s: int = Field(default=900, ge=0)
    severity: str = "warning"
    enabled: bool = True
    channel_ids: list[str] = Field(default_factory=list)


class ChannelIn(BaseModel):
    kind: str = "webhook"
    name: str = ""
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class SilenceIn(BaseModel):
    rule_id: str | None = None
    minutes: int = Field(default=60, ge=1, le=10080)
    reason: str = ""


@router.get("/alert-rules")
async def list_rules(ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    rows = await ctx.db.fetch(
        """SELECT r.id::text, r.name, r.metric, r.comparator, r.threshold::float8 AS threshold,
                  r.window_s, r.group_by, r.min_count, r.cooldown_s, r.severity, r.enabled,
                  r.channel_ids::text[] AS channel_ids, r.created_at,
                  (SELECT count(*) FROM alert_events e
                    WHERE e.rule_id = r.id AND e.state = 'firing') AS firing
           FROM alert_rules r WHERE r.project_id = %s::uuid ORDER BY r.created_at""",
        (ctx.project_id,),
    )
    return {"items": rows, "metrics": list(METRICS)}


@router.post("/alert-rules", status_code=201)
async def create_rule(body: RuleIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    if body.metric not in METRICS:
        body.metric = "p95_latency_ms"
    row = await ctx.db.fetchone(
        """INSERT INTO alert_rules (project_id, name, metric, comparator, threshold, window_s,
                                    group_by, min_count, cooldown_s, severity, enabled, channel_ids)
           VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::uuid[])
           RETURNING id::text, name, metric, comparator, threshold::float8 AS threshold,
                     window_s, group_by, min_count, cooldown_s, severity, enabled""",
        (
            ctx.project_id,
            body.name,
            body.metric,
            body.comparator,
            body.threshold,
            body.window_s,
            body.group_by,
            body.min_count,
            body.cooldown_s,
            body.severity,
            body.enabled,
            body.channel_ids,
        ),
    )
    await auth_repo.audit(
        ctx.db, ctx.project_id, ctx.principal.user_id, ctx.principal.label,
        "alert_rule.create", body.name, body.model_dump(),
    )
    return row or {}


@router.patch("/alert-rules/{rule_id}")
async def patch_rule(rule_id: str, body: RuleIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    row = await ctx.db.fetchone(
        """UPDATE alert_rules SET name = %s, metric = %s, comparator = %s, threshold = %s,
                  window_s = %s, group_by = %s, min_count = %s, cooldown_s = %s,
                  severity = %s, enabled = %s, channel_ids = %s::uuid[]
           WHERE id = %s::uuid AND project_id = %s::uuid
           RETURNING id::text, name, metric, comparator, threshold::float8 AS threshold,
                     window_s, group_by, min_count, cooldown_s, severity, enabled""",
        (
            body.name, body.metric, body.comparator, body.threshold, body.window_s,
            body.group_by, body.min_count, body.cooldown_s, body.severity, body.enabled,
            body.channel_ids, rule_id, ctx.project_id,
        ),
    )
    if not row:
        raise not_found("Alert rule")
    return row


@router.delete("/alert-rules/{rule_id}", status_code=204)
async def delete_rule(rule_id: str, ctx: Ctx = Depends(get_ctx)) -> None:
    ctx.principal.require("write")
    await ctx.db.execute(
        "DELETE FROM alert_rules WHERE id = %s::uuid AND project_id = %s::uuid",
        (rule_id, ctx.project_id),
    )


@router.get("/alert-events")
async def list_events(
    ctx: Ctx = Depends(get_ctx),
    state: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
) -> dict:
    ctx.principal.require("read")
    clause = "AND e.state = %s" if state else ""
    params: list[Any] = [ctx.project_id] + ([state] if state else []) + [limit]
    rows = await ctx.db.fetch(
        f"""SELECT e.id, e.rule_id::text, r.name AS rule, e.state, e.value::float8 AS value,
                   e.threshold::float8 AS threshold, e.dedup_key, e.first_seen, e.last_seen,
                   e.resolved_at, e.notified_at, e.meta
            FROM alert_events e JOIN alert_rules r ON r.id = e.rule_id
            WHERE e.project_id = %s::uuid {clause}
            ORDER BY e.last_seen DESC LIMIT %s""",
        params,
    )
    return {"items": rows}


@router.post("/alert-events/{event_id}/resolve")
async def resolve_event(event_id: int, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    row = await ctx.db.fetchone(
        """UPDATE alert_events SET state = 'resolved', resolved_at = now()
           WHERE id = %s AND project_id = %s::uuid
           RETURNING id, state, resolved_at""",
        (event_id, ctx.project_id),
    )
    if not row:
        raise not_found("Alert event")
    return row


@router.post("/alerts/evaluate")
async def evaluate_now(ctx: Ctx = Depends(get_ctx)) -> dict:
    """Run the evaluation loop immediately (also used by the UI's 'test' button)."""
    ctx.principal.require("write")
    transitions = await evaluate_project(ctx.db, ctx.settings, ctx.project_id)
    if transitions:
        from ..alerts.deliver import deliver

        await deliver(ctx.db, ctx.settings, ctx.project_id, transitions)
        await ctx.db.execute(
            "SELECT pg_notify('pulse_events', %s)",
            (json.dumps({"type": "alert", "project_id": ctx.project_id, "count": len(transitions)}),),
        )
    return {"transitions": transitions}


@router.get("/channels")
async def list_channels(ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    rows = await ctx.db.fetch(
        """SELECT id::text, kind, name, enabled, created_at,
                  (config - 'secret') AS config  -- never return signing secrets
           FROM channels WHERE project_id = %s::uuid ORDER BY created_at""",
        (ctx.project_id,),
    )
    return {"items": rows}


@router.post("/channels", status_code=201)
async def create_channel(body: ChannelIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    if body.kind not in ("webhook", "slack", "in_app"):
        body.kind = "webhook"
    row = await ctx.db.fetchone(
        """INSERT INTO channels (project_id, kind, name, config, enabled)
           VALUES (%s::uuid, %s, %s, %s::jsonb, %s)
           RETURNING id::text, kind, name, enabled, (config - 'secret') AS config""",
        (ctx.project_id, body.kind, body.name, json.dumps(body.config), body.enabled),
    )
    return row or {}


@router.post("/channels/{channel_id}/test")
async def test_channel_endpoint(channel_id: str, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    channel = await ctx.db.fetchone(
        "SELECT id::text, kind, config FROM channels WHERE id = %s::uuid AND project_id = %s::uuid",
        (channel_id, ctx.project_id),
    )
    if not channel:
        raise not_found("Channel")
    return await test_channel(ctx.db, ctx.settings, channel)


@router.delete("/channels/{channel_id}", status_code=204)
async def delete_channel(channel_id: str, ctx: Ctx = Depends(get_ctx)) -> None:
    ctx.principal.require("write")
    await ctx.db.execute(
        "DELETE FROM channels WHERE id = %s::uuid AND project_id = %s::uuid",
        (channel_id, ctx.project_id),
    )


@router.get("/silences")
async def list_silences(ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    rows = await ctx.db.fetch(
        """SELECT id::text, rule_id::text, starts_at, ends_at, reason
           FROM silences WHERE project_id = %s::uuid AND ends_at > now()
           ORDER BY ends_at DESC""",
        (ctx.project_id,),
    )
    return {"items": rows}


@router.post("/silences", status_code=201)
async def create_silence(body: SilenceIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    row = await ctx.db.fetchone(
        """INSERT INTO silences (project_id, rule_id, ends_at, reason, created_by)
           VALUES (%s::uuid, %s, now() + (%s || ' minutes')::interval, %s, %s)
           RETURNING id::text, starts_at, ends_at, reason""",
        (ctx.project_id, body.rule_id, body.minutes, body.reason, ctx.principal.user_id),
    )
    return row or {}
