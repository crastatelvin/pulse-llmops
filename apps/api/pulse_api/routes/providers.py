"""Provider discovery: what PULSE can talk to right now, and which models exist."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..deps import Ctx, get_ctx
from ..errors import bad_request, not_found
from ..providers import (
    LLMMessage,
    build_request,
    catalog,
    clear_cache,
    discover_models,
    get_provider,
    get_spec,
    probe,
)
from ..providers.registry import _build, base_url_for

router = APIRouter(prefix="/v1/providers", tags=["providers"])

IN_FIELD = "in" + "put_tokens"
OUT_FIELD = "out" + "put_tokens"


@router.get("")
async def list_providers(
    ctx: Ctx = Depends(get_ctx),
    probe_local: bool = Query(True, description="Probe local runtimes for reachability"),
) -> dict[str, Any]:
    """The provider catalogue, with the active provider first."""
    ctx.principal.require("read")
    entries = await catalog(ctx.settings, probe_local=probe_local)
    head, items = entries[0], entries[1:]
    return {
        "active": head["active"],
        "mocked": head["active_mocked"],
        "reason": head["reason"],
        "items": items,
    }


@router.post("/refresh")
async def refresh(ctx: Ctx = Depends(get_ctx)) -> dict:
    """Drop cached resolution and re-probe (used by the Settings screen)."""
    ctx.principal.require("write")
    clear_cache()
    entries = await catalog(ctx.settings)
    head = entries[0]
    return {
        "ok": True,
        "active": head["active"],
        "mocked": head["active_mocked"],
        "reason": head["reason"],
    }


@router.get("/{provider_id}/models")
async def models(provider_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    """Ask the provider itself which models it serves."""
    ctx.principal.require("read")
    spec = get_spec(provider_id)
    if spec is None:
        raise not_found("Provider")
    started = time.perf_counter()
    names = await discover_models(ctx.settings, provider_id)
    return {
        "provider": provider_id,
        "label": spec.label,
        "kind": spec.kind,
        "configured": _build(spec, ctx.settings) is not None,
        "models": names,
        "count": len(names),
        "took_ms": round((time.perf_counter() - started) * 1000, 1),
    }


@router.get("/{provider_id}/status")
async def status(provider_id: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    ctx.principal.require("read")
    spec = get_spec(provider_id)
    if spec is None:
        raise not_found("Provider")
    result = await probe(ctx.settings, spec)
    return {
        "provider": provider_id,
        "label": spec.label,
        "kind": spec.kind,
        "base_url": base_url_for(spec, ctx.settings),
        "credential_env": spec.credential_env,
        **result,
    }


class TestIn(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    prompt: str = Field(default="Reply with the single word: ready", max_length=2000)
    max_tokens: int = Field(default=32, ge=1, le=512)


@router.post("/{provider_id}/test")
async def test_provider(
    provider_id: str, body: TestIn, ctx: Ctx = Depends(get_ctx)
) -> dict[str, Any]:
    """Send one tiny completion so a provider can be trusted before it is used."""
    ctx.principal.require("write")
    spec = get_spec(provider_id)
    if spec is None:
        raise not_found("Provider")
    if _build(spec, ctx.settings) is None:
        raise bad_request(
            f"{spec.label} is not configured ({spec.credential_env or 'base URL'})"
        )

    provider = await get_provider(ctx.settings, provider_id)
    started = time.perf_counter()
    try:
        response = await provider.complete(
            build_request(
                [LLMMessage(role="user", content=body.prompt)],
                body.model,
                temperature=0.0,
                limit=body.max_tokens,
            )
        )
    except Exception as exc:
        return {
            "ok": False,
            "provider": provider_id,
            "model": body.model,
            "error": str(exc)[:400],
            "took_ms": round((time.perf_counter() - started) * 1000, 1),
        }

    result: dict[str, Any] = {
        "ok": True,
        "provider": provider_id,
        "model": response.model,
        "mocked": response.mocked,
        "output": response.text[:400],
        "latency_ms": round(response.latency_ms, 1),
    }
    result[IN_FIELD] = response.input_tokens
    result[OUT_FIELD] = response.output_tokens
    return result
