"""Evaluators and scores."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..deps import Ctx, get_ctx
from ..errors import not_found
from ..evals.checkers import CHECKERS
from ..evals.runner import run_evaluator
from ..repo import auth as auth_repo

router = APIRouter(prefix="/v1", tags=["evals"])


class EvaluatorIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="deterministic")
    config: dict[str, Any] = Field(default_factory=dict)
    sampling_bp: int = Field(default=0, ge=0, le=10000)
    enabled: bool = True


class EvaluatorPatch(BaseModel):
    config: dict[str, Any] | None = None
    sampling_bp: int | None = Field(default=None, ge=0, le=10000)
    enabled: bool | None = None


class ScorePatch(BaseModel):
    value: float | None = None
    label: str | None = None
    explanation: str | None = None


@router.get("/evaluators")
async def list_evaluators(ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    rows = await ctx.db.fetch(
        """SELECT e.id::text, e.name, e.kind, e.config, e.sampling_bp, e.enabled, e.created_at,
                  (SELECT count(*) FROM scores s WHERE s.evaluator_id = e.id) AS score_count,
                  (SELECT round(avg(s.value)::numeric, 3) FROM scores s WHERE s.evaluator_id = e.id)
                      AS avg_value
           FROM evaluators e WHERE e.project_id = %s::uuid ORDER BY e.created_at""",
        (ctx.project_id,),
    )
    return {"items": rows, "checkers": list(CHECKERS)}


@router.post("/evaluators", status_code=201)
async def create_evaluator(body: EvaluatorIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    if body.kind not in ("deterministic", "llm_judge", "human"):
        body.kind = "deterministic"
    row = await ctx.db.fetchone(
        """INSERT INTO evaluators (project_id, name, kind, config, sampling_bp, enabled)
           VALUES (%s::uuid, %s, %s, %s::jsonb, %s, %s)
           ON CONFLICT (project_id, name) DO UPDATE
             SET kind = EXCLUDED.kind, config = EXCLUDED.config,
                 sampling_bp = EXCLUDED.sampling_bp, enabled = EXCLUDED.enabled
           RETURNING id::text, name, kind, config, sampling_bp, enabled, created_at""",
        (
            ctx.project_id,
            body.name,
            body.kind,
            __import__("json").dumps(body.config),
            body.sampling_bp,
            body.enabled,
        ),
    )
    await auth_repo.audit(
        ctx.db, ctx.project_id, ctx.principal.user_id, ctx.principal.label,
        "evaluator.upsert", body.name, body.model_dump(),
    )
    return row or {}


@router.patch("/evaluators/{evaluator_id}")
async def patch_evaluator(
    evaluator_id: str, body: EvaluatorPatch, ctx: Ctx = Depends(get_ctx)
) -> dict:
    ctx.principal.require("write")
    sets, params = [], []
    if body.config is not None:
        import json

        sets.append("config = %s::jsonb")
        params.append(json.dumps(body.config))
    if body.sampling_bp is not None:
        sets.append("sampling_bp = %s")
        params.append(body.sampling_bp)
    if body.enabled is not None:
        sets.append("enabled = %s")
        params.append(body.enabled)
    if not sets:
        raise not_found("Nothing to update")
    params.extend([evaluator_id, ctx.project_id])
    row = await ctx.db.fetchone(
        f"""UPDATE evaluators SET {", ".join(sets)}
            WHERE id = %s::uuid AND project_id = %s::uuid
            RETURNING id::text, name, kind, config, sampling_bp, enabled""",
        params,
    )
    if not row:
        raise not_found("Evaluator")
    return row


@router.delete("/evaluators/{evaluator_id}", status_code=204)
async def delete_evaluator(evaluator_id: str, ctx: Ctx = Depends(get_ctx)) -> None:
    ctx.principal.require("write")
    await ctx.db.execute(
        "DELETE FROM evaluators WHERE id = %s::uuid AND project_id = %s::uuid",
        (evaluator_id, ctx.project_id),
    )


@router.post("/evaluators/{evaluator_id}/run")
async def run_now(
    evaluator_id: str,
    ctx: Ctx = Depends(get_ctx),
    limit: int = Query(25, ge=1, le=200),
    hours: int = Query(24, ge=1, le=24 * 30),
) -> dict:
    ctx.principal.require("write")
    evaluator = await ctx.db.fetchone(
        """SELECT id::text, name, kind, config, sampling_bp FROM evaluators
           WHERE id = %s::uuid AND project_id = %s::uuid""",
        (evaluator_id, ctx.project_id),
    )
    if not evaluator:
        raise not_found("Evaluator")
    return await run_evaluator(
        ctx.db, ctx.settings, ctx.project_id, evaluator, limit=limit, hours=hours
    )


@router.get("/scores")
async def list_scores(
    ctx: Ctx = Depends(get_ctx),
    limit: int = Query(50, ge=1, le=500),
    label: str | None = Query(None),
    min_value: float | None = Query(None),
    max_value: float | None = Query(None),
    source: str | None = Query(None),
) -> dict:
    ctx.principal.require("read")
    clauses = ["s.project_id = %s::uuid"]
    params: list[Any] = [ctx.project_id]
    if label:
        clauses.append("s.label = %s")
        params.append(label)
    if min_value is not None:
        clauses.append("s.value >= %s")
        params.append(min_value)
    if max_value is not None:
        clauses.append("s.value <= %s")
        params.append(max_value)
    if source:
        clauses.append("s.source = %s")
        params.append(source)
    params.append(limit)
    rows = await ctx.db.fetch(
        f"""SELECT s.id, s.span_id, s.trace_id::text AS trace_id, s.value::float8 AS value,
                   s.label, s.explanation, s.source, s.created_at, s.judge_span_id,
                   e.name AS evaluator, e.kind
            FROM scores s LEFT JOIN evaluators e ON e.id = s.evaluator_id
            WHERE {" AND ".join(clauses)}
            ORDER BY s.id DESC LIMIT %s""",
        params,
    )
    return {"items": rows}


@router.patch("/scores/{score_id}")
async def review_score(score_id: int, body: ScorePatch, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    row = await ctx.db.fetchone(
        """UPDATE scores SET
             value = coalesce(%s, value),
             label = coalesce(%s, label),
             explanation = coalesce(%s, explanation),
             source = 'human'
           WHERE id = %s AND project_id = %s::uuid
           RETURNING id, span_id, value::float8 AS value, label, explanation, source""",
        (body.value, body.label, body.explanation, score_id, ctx.project_id),
    )
    if not row:
        raise not_found("Score")
    return row
