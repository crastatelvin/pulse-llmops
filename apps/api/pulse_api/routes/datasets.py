"""Datasets, experiment runs, and honest comparison between two runs.

The comparison reports a **paired bootstrap** confidence interval on the mean
difference, so the UI can say "not distinguishable from noise" instead of
implying a 0.02 improvement is real.
"""

from __future__ import annotations

import json
import random
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..deps import Ctx, get_ctx
from ..errors import Problem, not_found
from ..providers import NoProviderConfigured, get_provider
from ..providers.base import LLMRequest

router = APIRouter(prefix="/v1", tags=["datasets"])


class DatasetIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""


class ItemIn(BaseModel):
    input: Any
    expected: Any | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class RunIn(BaseModel):
    model: str | None = None
    prompt_version_id: str | None = None
    limit: int = Field(default=25, ge=1, le=200)
    temperature: float = 0.2


@router.get("/datasets")
async def list_datasets(ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    rows = await ctx.db.fetch(
        """SELECT d.id::text, d.name, d.description, d.created_at,
                  (SELECT count(*) FROM dataset_items i WHERE i.dataset_id = d.id) AS item_count,
                  (SELECT count(*) FROM experiments e WHERE e.dataset_id = d.id) AS experiment_count
           FROM datasets d WHERE d.project_id = %s::uuid ORDER BY d.created_at DESC""",
        (ctx.project_id,),
    )
    return {"items": rows}


@router.post("/datasets", status_code=201)
async def create_dataset(body: DatasetIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    row = await ctx.db.fetchone(
        """INSERT INTO datasets (project_id, name, description) VALUES (%s::uuid, %s, %s)
           ON CONFLICT (project_id, name) DO UPDATE SET description = EXCLUDED.description
           RETURNING id::text, name, description, created_at""",
        (ctx.project_id, body.name, body.description),
    )
    return row or {}


@router.get("/datasets/{dataset_id}/items")
async def list_items(
    dataset_id: str, ctx: Ctx = Depends(get_ctx), limit: int = Query(100, ge=1, le=500)
) -> dict:
    ctx.principal.require("read")
    rows = await ctx.db.fetch(
        """SELECT i.id::text, i.input, i.expected, i.meta, i.created_at
           FROM dataset_items i JOIN datasets d ON d.id = i.dataset_id
           WHERE i.dataset_id = %s::uuid AND d.project_id = %s::uuid
           ORDER BY i.created_at ASC LIMIT %s""",
        (dataset_id, ctx.project_id, limit),
    )
    return {"items": rows}


@router.post("/datasets/{dataset_id}/items", status_code=201)
async def add_item(dataset_id: str, body: ItemIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    owner = await ctx.db.fetchone(
        "SELECT id FROM datasets WHERE id = %s::uuid AND project_id = %s::uuid",
        (dataset_id, ctx.project_id),
    )
    if not owner:
        raise not_found("Dataset")
    row = await ctx.db.fetchone(
        """INSERT INTO dataset_items (dataset_id, input, expected, meta)
           VALUES (%s::uuid, %s::jsonb, %s::jsonb, %s::jsonb)
           RETURNING id::text, created_at""",
        (
            dataset_id,
            json.dumps(body.input if isinstance(body.input, (dict, list)) else {"text": body.input}),
            json.dumps(body.expected),
            json.dumps(body.meta),
        ),
    )
    return row or {}


def _prompt_text(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    if isinstance(payload, dict):
        for key in ("text", "prompt", "content", "question", "input"):
            if key in payload:
                return _prompt_text(payload[key])
        return json.dumps(payload)
    return json.dumps(payload)


@router.post("/datasets/{dataset_id}/run", status_code=201)
async def run_experiment(dataset_id: str, body: RunIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    """Run a dataset through one model or prompt version and record an experiment."""
    ctx.principal.require("write")
    dataset = await ctx.db.fetchone(
        "SELECT id::text, name FROM datasets WHERE id = %s::uuid AND project_id = %s::uuid",
        (dataset_id, ctx.project_id),
    )
    if not dataset:
        raise not_found("Dataset")

    items = await ctx.db.fetch(
        """SELECT id::text, input, expected FROM dataset_items
           WHERE dataset_id = %s::uuid ORDER BY created_at ASC LIMIT %s""",
        (dataset_id, body.limit),
    )
    if not items:
        raise not_found("Dataset items")

    try:
        provider = await get_provider(ctx.settings)
    except NoProviderConfigured as exc:
        raise Problem(503, "No model provider configured", str(exc)) from exc
    model = body.model or ctx.settings.default_model
    messages_template: list[dict[str, Any]] | None = None
    if body.prompt_version_id:
        version = await ctx.db.fetchone(
            "SELECT messages FROM prompt_versions WHERE id = %s::uuid", (body.prompt_version_id,)
        )
        if version:
            messages_template = version["messages"]

    experiment = await ctx.db.fetchone(
        """INSERT INTO experiments (project_id, dataset_id, prompt_version_id, model, status)
           VALUES (%s::uuid, %s::uuid, %s, %s, 'running')
           RETURNING id::text, started_at""",
        (ctx.project_id, dataset_id, body.prompt_version_id, model),
    )
    experiment_id = (experiment or {}).get("id")

    scores: list[float] = []
    for item in items:
        user_content = _prompt_text(item["input"])
        messages = (
            [
                {"role": m.get("role", "user"), "content": str(m.get("content", "")).replace("{{input}}", user_content)}
                for m in messages_template
            ]
            if messages_template
            else [{"role": "user", "content": user_content}]
        )
        try:
            response = await provider.complete(
                LLMRequest(messages=messages, model=model, temperature=body.temperature)  # type: ignore[arg-type]
            )
            score = 0.0
            explanation = ""
            if item.get("expected") is not None:
                expected = _prompt_text(item["expected"]).strip().lower()
                score = 1.0 if expected and expected in response.text.lower() else 0.0
                explanation = "expected substring " + ("found" if score else "missing")
            scores.append(score)
            await ctx.db.execute(
                """INSERT INTO experiment_items (experiment_id, dataset_item_id, output, scores,
                                                 cost_usd, latency_ms)
                   VALUES (%s::uuid, %s::uuid, %s, %s::jsonb, %s, %s)""",
                (
                    experiment_id,
                    item["id"],
                    response.text,
                    json.dumps({"substring_match": score, "explanation": explanation}),
                    0.0,
                    int(response.latency_ms),
                ),
            )
        except Exception as exc:
            await ctx.db.execute(
                """INSERT INTO experiment_items (experiment_id, dataset_item_id, output, scores, error)
                   VALUES (%s::uuid, %s::uuid, '', '{}'::jsonb, %s)""",
                (experiment_id, item["id"], str(exc)[:500]),
            )

    summary = {
        "items": len(items),
        "mean_score": round(sum(scores) / len(scores), 4) if scores else 0.0,
        "provider": provider.name,
    }
    await ctx.db.execute(
        "UPDATE experiments SET status = 'finished', finished_at = now(), summary = %s::jsonb WHERE id = %s::uuid",
        (json.dumps(summary), experiment_id),
    )
    return {"experiment_id": experiment_id, "summary": summary}


@router.get("/experiments")
async def list_experiments(ctx: Ctx = Depends(get_ctx), dataset_id: str | None = None) -> dict:
    ctx.principal.require("read")
    # one of two fixed strings, never user input
    clause = "AND e.dataset_id = %s::uuid" if dataset_id else ""  # noqa: S608
    params: list[Any] = [ctx.project_id] + ([dataset_id] if dataset_id else [])
    rows = await ctx.db.fetch(
        f"""SELECT e.id::text, e.dataset_id::text, d.name AS dataset, e.model, e.status,  -- noqa: S608
                   e.started_at, e.finished_at, e.summary
            FROM experiments e JOIN datasets d ON d.id = e.dataset_id
            WHERE e.project_id = %s::uuid {clause}
            ORDER BY e.started_at DESC LIMIT 50""",
        params,
    )
    return {"items": rows}


def _bootstrap(
    a: list[float], b: list[float], iterations: int = 1000, seed: int = 7
) -> dict[str, float]:
    """Paired bootstrap on the mean difference (a - b)."""
    n = min(len(a), len(b))
    if n == 0:
        return {"mean_diff": 0.0, "ci_low": 0.0, "ci_high": 0.0, "p_two_sided": 1.0}
    rng = random.Random(seed)
    diffs = [a[i] - b[i] for i in range(n)]
    observed = sum(diffs) / n
    samples = []
    for _ in range(iterations):
        total = 0.0
        for _ in range(n):
            total += diffs[rng.randrange(n)]
        samples.append(total / n)
    samples.sort()
    lo = samples[int(0.025 * iterations)]
    hi = samples[int(0.975 * iterations) - 1]
    extreme = sum(1 for s in samples if (s <= 0) != (observed <= 0))
    return {
        "mean_diff": round(observed, 4),
        "ci_low": round(lo, 4),
        "ci_high": round(hi, 4),
        "p_two_sided": round(extreme / iterations, 4),
        "n": n,
    }


@router.get("/experiments/compare")
async def compare(
    ctx: Ctx = Depends(get_ctx),
    a: str = Query(...),
    b: str = Query(...),
) -> dict:
    ctx.principal.require("read")
    rows = await ctx.db.fetch(
        """SELECT experiment_id::text, dataset_item_id::text,
                  coalesce((scores->>'substring_match')::float8, 0) AS score
           FROM experiment_items
           WHERE experiment_id IN (%s::uuid, %s::uuid)""",
        (a, b),
    )
    by_item: dict[str, dict[str, float]] = {}
    for row in rows:
        by_item.setdefault(row["dataset_item_id"], {})[row["experiment_id"]] = float(row["score"])
    paired = [(v[a], v[b]) for v in by_item.values() if a in v and b in v]
    stats = _bootstrap([p[0] for p in paired], [p[1] for p in paired]) if paired else {
        "mean_diff": 0.0, "ci_low": 0.0, "ci_high": 0.0, "p_two_sided": 1.0, "n": 0
    }
    return {
        "a": a,
        "b": b,
        "paired_items": len(paired),
        "stats": stats,
        "verdict": (
            "distinguishable"
            if stats["ci_low"] > 0 or stats["ci_high"] < 0
            else "not distinguishable from noise"
        ),
    }


@router.get("/experiments/{experiment_id}")
async def experiment_detail(experiment_id: str, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    head = await ctx.db.fetchone(
        """SELECT id::text, dataset_id::text, model, status, started_at, finished_at, summary
           FROM experiments WHERE id = %s::uuid AND project_id = %s::uuid""",
        (experiment_id, ctx.project_id),
    )
    if not head:
        raise not_found("Experiment")
    items = await ctx.db.fetch(
        """SELECT id, dataset_item_id::text, output, scores, cost_usd::float8 AS cost_usd,
                  latency_ms, error
           FROM experiment_items WHERE experiment_id = %s::uuid ORDER BY id""",
        (experiment_id,),
    )
    return {"experiment": head, "items": items}
