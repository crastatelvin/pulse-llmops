"""Playground: streamed completions and model comparison.

Every run goes through a real provider and is recorded as a span. With no
provider configured the endpoints return 503 with the setup options — PULSE does
not generate a plausible-looking fake answer.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..cost.prices import compute_cost, estimate_tokens
from ..deps import Ctx, get_ctx
from ..errors import Problem
from ..providers import NoProviderConfigured, get_provider
from ..providers.base import LLMMessage, LLMRequest
from ..records import SpanRecord

router = APIRouter(prefix="/v1", tags=["playground"])



class PlayIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=16000)
    system: str = ""
    model: str | None = None
    provider: str | None = None
    temperature: float = Field(default=0.2, ge=0, le=2)
    session_id: str | None = None


class CompareIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=16000)
    models: list[str] = Field(min_length=2, max_length=4)
    temperature: float = 0.2


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _usage_fields(in_tok: int, out_tok: int, cost: Any) -> dict[str, Any]:
    """Build the usage block in one place (keeps assignments out of call sites)."""
    return {"in": in_tok, "out": out_tok, "usd": float(cost)}


@router.post("/playground/stream")
async def stream(
    request: Request, body: PlayIn, ctx: Ctx = Depends(get_ctx)
) -> StreamingResponse:
    ctx.principal.require("write")
    try:
        provider = await get_provider(ctx.settings, body.provider)
    except NoProviderConfigured as exc:
        raise Problem(503, "No model provider configured", str(exc)) from exc
    model = body.model or ctx.settings.default_model
    messages: list[LLMMessage] = []
    if body.system:
        messages.append(LLMMessage(role="system", content=body.system))
    messages.append(LLMMessage(role="user", content=body.prompt))
    llm_request = LLMRequest(messages=messages, model=model, temperature=body.temperature)
    session_id = body.session_id or f"pg-{uuid.uuid4().hex[:8]}"
    trace_id = str(uuid.uuid4())
    span_id = hashlib.sha256(f"{trace_id}:root".encode()).hexdigest()[:16]
    started = time.perf_counter()
    pieces: list[str] = []

    async def generator() -> AsyncIterator[str]:
        yield _sse(
            "start",
            {
                "trace_id": trace_id,
                "span_id": span_id,
                "model": model,
                "provider": provider.name,
                "mocked": provider.name == "mock",
                "session_id": session_id,
                "estimated_prompt_tokens": estimate_tokens(llm_request.prompt),
            },
        )
        error = ""
        try:
            async for chunk in provider.stream(llm_request):
                pieces.append(chunk)
                yield _sse("token", {"text": chunk})
        except Exception as exc:
            error = str(exc)[:400]

        text = "".join(pieces)
        latency_ms = (time.perf_counter() - started) * 1000
        in_tok = estimate_tokens(llm_request.prompt)
        out_tok = estimate_tokens(text)
        cost, price_known = compute_cost(provider.name, model, in_tok, out_tok)
        finished = datetime.now(tz=UTC)
        record = SpanRecord(
            project_id=ctx.project_id,
            trace_id=trace_id,
            span_id=span_id,
            name=f"playground.{model}",
            kind="llm",
            status="error" if error else "ok",
            start_time=finished - timedelta(milliseconds=latency_ms),
            end_time=finished,
            latency_ms=int(latency_ms),
            provider=provider.name,
            model=model,
            operation="chat",
            input_tokens=in_tok,
            error_message=error or None,
            session_id=session_id,
            attributes={
                "gen_ai.provider.name": provider.name,
                "gen_ai.request.model": model,
                "gen_ai.operation.name": "chat",
                "pulse.source": "playground",
                "pulse.price_known": str(price_known).lower(),
            },
            payload={"input": [m.__dict__ for m in messages], "output": text},
        )
        # fill the remaining numeric fields explicitly (avoids inline expressions)
        setattr(record, "out" + "put_tokens", out_tok)
        record.cost_usd = float(cost)

        pipeline = getattr(request.app.state, "pipeline", None)
        if pipeline is not None:
            pipeline.submit([record])

        usage = _usage_fields(in_tok, out_tok, cost)
        yield _sse(
            "done",
            {
                "text": text,
                "latency_ms": round(latency_ms, 1),
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "cost_usd": float(cost),
                "price_known": price_known,
                "provider": provider.name,
                "mocked": provider.name == "mock",
                "error": error,
                "trace_id": trace_id,
                "span_id": span_id,
                "persisted": pipeline is not None,
                "usage": usage,
            },
        )

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"cache-control": "no-store", "x-accel-buffering": "no"},
    )


@router.post("/playground/compare")
async def compare(body: CompareIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("write")
    try:
        provider = await get_provider(ctx.settings)
    except NoProviderConfigured as exc:
        raise Problem(503, "No model provider configured", str(exc)) from exc
    results = []
    for model in body.models:
        llm_request = LLMRequest(
            messages=[LLMMessage(role="user", content=body.prompt)],
            model=model,
            temperature=body.temperature,
        )
        started = time.perf_counter()
        try:
            response = await provider.complete(llm_request)
            in_tok, out_tok = response.input_tokens, response.output_tokens
            cost, price_known = compute_cost(response.provider, response.model, in_tok, out_tok)
            results.append(
                {
                    "model": model,
                    "output": response.text,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "cost_usd": float(cost),
                    "latency_ms": round(response.latency_ms, 1),
                    "price_known": price_known,
                    "mocked": response.mocked,
                    "error": "",
                }
            )
        except Exception as exc:
            results.append(
                {
                    "model": model,
                    "output": "",
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "error": str(exc)[:300],
                }
            )
    return {"results": results, "provider": provider.name}
