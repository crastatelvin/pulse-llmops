"""Prompt management: versions, labels, diffs, runs and A/B comparison."""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..cost.prices import compute_cost, estimate_tokens
from ..deps import Ctx, get_ctx
from ..errors import Problem, bad_request, not_found
from ..providers import NoProviderConfigured, get_provider
from ..providers.base import LLMRequest
from ..repo import auth as auth_repo

router = APIRouter(prefix="/v1", tags=["prompts"])

VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}")


class PromptIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""


class VersionIn(BaseModel):
    messages: list[dict[str, Any]]
    model_params: dict[str, Any] = Field(default_factory=dict)
    commit_message: str = ""


class LabelIn(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    version_id: str


class RunIn(BaseModel):
    inputs: dict[str, Any] = Field(default_factory=dict)
    model: str | None = None
    version_id: str | None = None
    temperature: float = 0.2


def render(messages: list[dict[str, Any]], inputs: dict[str, Any]) -> list[dict[str, str]]:
    out = []
    for message in messages:
        content = str(message.get("content", ""))
        content = VAR_RE.sub(lambda m: str(inputs.get(m.group(1), "")), content)
        out.append({"role": str(message.get("role", "user")), "content": content})
    return out


def variables(messages: list[dict[str, Any]]) -> list[str]:
    found: list[str] = []
    for message in messages:
        for name in VAR_RE.findall(str(message.get("content", ""))):
            if name not in found:
                found.append(name)
    return found


@router.get("/prompts")
async def list_prompts(ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    rows = await ctx.db.fetch(
        """SELECT p.id::text, p.name, p.description, p.created_at,
                  (SELECT count(*) FROM prompt_versions v WHERE v.prompt_id = p.id) AS version_count,
                  (SELECT v2.version FROM prompt_labels l
                     JOIN prompt_versions v2 ON v2.id = l.version_id
                     WHERE l.prompt_id = p.id AND l.label = 'production' LIMIT 1) AS production_version
           FROM prompts p WHERE p.project_id = %s::uuid ORDER BY p.created_at DESC""",
        (ctx.project_id,),
    )
    return {"items": rows}


@router.post("/prompts", status_code=201)
async def create_prompt(body: PromptIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    row = await ctx.db.fetchone(
        """INSERT INTO prompts (project_id, name, description) VALUES (%s::uuid, %s, %s)
           ON CONFLICT (project_id, name) DO UPDATE SET description = EXCLUDED.description
           RETURNING id::text, name, description, created_at""",
        (ctx.project_id, body.name, body.description),
    )
    return row or {}


@router.get("/prompt-versions")
async def list_prompt_versions(ctx: Ctx = Depends(get_ctx)) -> dict:
    """Every prompt version in the project, for pickers that do not know the prompt.

    Datasets and experiment runs need to choose a version without first choosing
    a prompt, so this returns a flat, labelled list.
    """
    ctx.principal.require("read")
    rows = await ctx.db.fetch(
        """SELECT v.id::text, v.version, v.commit_message, v.created_at,
                  p.id::text AS prompt_id, p.name AS prompt_name,
                  (SELECT l.label FROM prompt_labels l
                    WHERE l.prompt_id = p.id AND l.version_id = v.id LIMIT 1) AS label
           FROM prompt_versions v
           JOIN prompts p ON p.id = v.prompt_id
           WHERE p.project_id = %s::uuid
           ORDER BY p.name, v.version DESC""",
        (ctx.project_id,),
    )
    return {"items": rows}

@router.get("/prompts/{prompt_id}")
async def get_prompt(prompt_id: str, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    prompt = await ctx.db.fetchone(
        "SELECT id::text, name, description, created_at FROM prompts WHERE id = %s::uuid AND project_id = %s::uuid",
        (prompt_id, ctx.project_id),
    )
    if not prompt:
        raise not_found("Prompt")
    versions = await ctx.db.fetch(
        """SELECT id::text, version, messages, model_params, commit_message, created_at
           FROM prompt_versions WHERE prompt_id = %s::uuid ORDER BY version DESC""",
        (prompt_id,),
    )
    labels = await ctx.db.fetch(
        "SELECT label, version_id::text FROM prompt_labels WHERE prompt_id = %s::uuid",
        (prompt_id,),
    )
    for item in versions:
        item["variables"] = variables(item["messages"] or [])
    return {"prompt": prompt, "versions": versions, "labels": labels}


@router.post("/prompts/{prompt_id}/versions", status_code=201)
async def add_version(prompt_id: str, body: VersionIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    if not body.messages:
        raise bad_request("A version needs at least one message")
    owner = await ctx.db.fetchone(
        "SELECT id FROM prompts WHERE id = %s::uuid AND project_id = %s::uuid",
        (prompt_id, ctx.project_id),
    )
    if not owner:
        raise not_found("Prompt")
    row = await ctx.db.fetchone(
        """INSERT INTO prompt_versions (prompt_id, version, messages, model_params,
                                        commit_message, created_by)
           VALUES (%s::uuid,
                   coalesce((SELECT max(version) + 1 FROM prompt_versions WHERE prompt_id = %s::uuid), 1),
                   %s::jsonb, %s::jsonb, %s, %s)
           RETURNING id::text, version, messages, model_params, commit_message, created_at""",
        (
            prompt_id,
            prompt_id,
            json.dumps(body.messages),
            json.dumps(body.model_params),
            body.commit_message,
            ctx.principal.user_id,
        ),
    )
    await auth_repo.audit(
        ctx.db, ctx.project_id, ctx.principal.user_id, ctx.principal.label,
        "prompt.version", f"{prompt_id}:{(row or {}).get('version')}", {"commit": body.commit_message},
    )
    return row or {}


@router.post("/prompts/{prompt_id}/labels")
async def set_label(prompt_id: str, body: LabelIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    await ctx.db.execute(
        """INSERT INTO prompt_labels (prompt_id, label, version_id) VALUES (%s::uuid, %s, %s::uuid)
           ON CONFLICT (prompt_id, label) DO UPDATE SET version_id = EXCLUDED.version_id,
                                                        updated_at = now()""",
        (prompt_id, body.label, body.version_id),
    )
    await auth_repo.audit(
        ctx.db, ctx.project_id, ctx.principal.user_id, ctx.principal.label,
        "prompt.label", f"{prompt_id}:{body.label}", {"version_id": body.version_id},
    )
    return {"ok": True, "label": body.label, "version_id": body.version_id}


async def _resolve_version(
    ctx: Ctx, prompt_id: str, version_id: str | None, label: str | None = None
) -> dict:
    if version_id:
        row = await ctx.db.fetchone(
            "SELECT id::text, version, messages, model_params FROM prompt_versions WHERE id = %s::uuid",
            (version_id,),
        )
    elif label:
        row = await ctx.db.fetchone(
            """SELECT v.id::text, v.version, v.messages, v.model_params
               FROM prompt_labels l JOIN prompt_versions v ON v.id = l.version_id
               WHERE l.prompt_id = %s::uuid AND l.label = %s""",
            (prompt_id, label),
        )
        if row is None:
            row = await ctx.db.fetchone(
                """SELECT id::text, version, messages, model_params FROM prompt_versions
                   WHERE prompt_id = %s::uuid ORDER BY version DESC LIMIT 1""",
                (prompt_id,),
            )
    else:
        # No explicit version and no matching label: fall back to the newest
        # version so an A/B run on a fresh prompt still works.
        row = await ctx.db.fetchone(
            """SELECT id::text, version, messages, model_params FROM prompt_versions
               WHERE prompt_id = %s::uuid ORDER BY version DESC LIMIT 1""",
            (prompt_id,),
        )
    if not row:
        raise not_found("Prompt version")
    return row


async def _run(ctx: Ctx, version: dict[str, Any], body: RunIn) -> dict:
    try:
        provider = await get_provider(ctx.settings)
    except NoProviderConfigured as exc:
        raise Problem(503, "No model provider configured", str(exc)) from exc
    model = body.model or (version.get("model_params") or {}).get("model") or ctx.settings.default_model
    messages = render(version["messages"] or [], body.inputs)
    response = await provider.complete(
        LLMRequest(messages=messages, model=model, temperature=body.temperature)  # type: ignore[arg-type]
    )
    cost, known = compute_cost(
        response.provider, response.model, response.input_tokens, response.output_tokens
    )
    in_tok = response.input_tokens
    out_tok = response.output_tokens
    return {
        "version": version["version"],
        "version_id": version["id"],
        "model": response.model,
        "provider": response.provider,
        "output": response.text,
        "latency_ms": round(response.latency_ms, 1),
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cost_usd": float(cost),
        "price_known": known,
        "rendered_messages": messages,
        "estimated_prompt_tokens": estimate_tokens(
            "\n".join(m["content"] for m in messages)
        ),
    }


@router.post("/prompts/{prompt_id}/run")
async def run_prompt(prompt_id: str, body: RunIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    version = await _resolve_version(ctx, prompt_id, body.version_id)
    result = await _run(ctx, version, body)
    await ctx.db.execute(
        """INSERT INTO prompt_runs (project_id, prompt_version_id, output, cost_usd)
           VALUES (%s::uuid, %s::uuid, %s, %s)""",
        (ctx.project_id, version["id"], result["output"], result["cost_usd"]),
    )
    return result


class ABIn(BaseModel):
    inputs: dict[str, Any] = Field(default_factory=dict)
    version_a: str | None = None
    version_b: str | None = None
    model: str | None = None
    temperature: float = 0.2


@router.post("/prompts/{prompt_id}/ab")
async def compare_versions(prompt_id: str, body: ABIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    """Run two versions on the same input and return both, plus a diff summary."""
    ctx.principal.require("write")
    a = await _resolve_version(ctx, prompt_id, body.version_a, label="production")
    b = await _resolve_version(ctx, prompt_id, body.version_b)
    run_a = await _run(ctx, a, RunIn(inputs=body.inputs, model=body.model, temperature=body.temperature))
    run_b = await _run(ctx, b, RunIn(inputs=body.inputs, model=body.model, temperature=body.temperature))
    return {
        "a": run_a,
        "b": run_b,
        "delta": {
            "cost_usd": round(run_b["cost_usd"] - run_a["cost_usd"], 8),
            "latency_ms": round(run_b["latency_ms"] - run_a["latency_ms"], 1),
            "output_tokens": run_b["output_tokens"] - run_a["output_tokens"],
        },
        "identical": run_a["output"] == run_b["output"],
    }
