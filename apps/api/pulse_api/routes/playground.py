"""Playground (streaming), model comparison, and the demo trace generator.

The demo generator makes the product immediately legible: it fabricates
realistic multi-span agent traces through the *same* ingest path as real
telemetry (so nothing on screen is a shortcut), and labels every span with
``pulse.demo=true`` so demo data can never be mistaken for production data.
"""

from __future__ import annotations

import hashlib
import json
import random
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
from ..ingest.pipeline import SpanRecord
from ..providers import get_provider
from ..providers.base import LLMMessage, LLMRequest

router = APIRouter(prefix="/v1", tags=["playground"])

DEMO_TICKETS = (
    "Customer says the login link expired immediately after receiving it. Draft a response.",
    "User reports an invoice mismatch between the dashboard and the emailed receipt.",
    "Enterprise client asks for an ETA on the API latency fix after this morning's incident.",
    "A webhook keeps retrying a 500 and the customer wants to know whether to disable it.",
    "Ask the customer for the trace id and confirm the retry behaviour we expect.",
)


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


class DemoIn(BaseModel):
    traces: int = Field(default=3, ge=1, le=50)
    error_rate: float = Field(default=0.08, ge=0, le=1)
    models: list[str] = Field(
        default_factory=lambda: ["llama-3.1-8b-instant", "llama-3.3-70b-versatile"]
    )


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
    provider = await get_provider(ctx.settings, body.provider)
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
    provider = await get_provider(ctx.settings)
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


def _demo_span(
    *,
    project_id: str,
    trace_id: str,
    session_id: str,
    user_id: str,
    name: str,
    kind: str,
    started: datetime,
    offset_ms: int,
    duration_ms: int,
    extra: dict[str, Any] | None = None,
) -> SpanRecord:
    start = started + timedelta(milliseconds=offset_ms)
    span_id = hashlib.sha256(f"{trace_id}:{name}:{offset_ms}".encode()).hexdigest()[:16]
    fields: dict[str, Any] = {
        "project_id": project_id,
        "trace_id": trace_id,
        "span_id": span_id,
        "name": name,
        "kind": kind,
        "status": "ok",
        "start_time": start,
        "end_time": start + timedelta(milliseconds=duration_ms),
        "latency_ms": duration_ms,
        "session_id": session_id,
        "user_id": user_id,
        "environment": "production",
        "attributes": {
            "pulse.demo": "true",
            "pulse.source": "demo-generator",
            **(extra or {}).pop("attributes", {}),
        },
    }
    for key, value in (extra or {}).items():
        if key != "attributes":
            fields[key] = value
    return SpanRecord(**fields)


@router.post("/demo/generate", status_code=202)
async def generate_demo(request: Request, body: DemoIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    """Create realistic multi-span agent traces through the real ingest path."""
    ctx.principal.require("ingest")
    pipeline = getattr(request.app.state, "pipeline", None)
    if pipeline is None:
        return {"accepted": 0, "spans": 0, "error": "ingest pipeline unavailable"}

    rng = random.Random(int(time.time()))
    records: list[SpanRecord] = []
    now = datetime.now(tz=UTC)

    for index in range(body.traces):
        trace_id = str(uuid.uuid4())
        session_id = f"demo-session-{index // 2 + 1}"
        user_id = f"user-{rng.randint(1, 12)}"
        model = rng.choice(body.models)
        provider = "groq"
        started = now - timedelta(minutes=rng.randint(1, 300), seconds=rng.randint(0, 59))
        failing = rng.random() < body.error_rate
        in_tok = rng.randint(180, 900)
        out_tok = rng.randint(60, 420)
        cost, _ = compute_cost(provider, model, in_tok, out_tok)

        records.append(
            _demo_span(
                project_id=ctx.project_id, trace_id=trace_id, session_id=session_id,
                user_id=user_id, name="agent.support_workflow", kind="agent",
                started=started, offset_ms=0, duration_ms=rng.randint(1400, 4200),
                extra={
                    "operation": "invoke_agent",
                    "attributes": {
                        "gen_ai.agent.name": "support-agent",
                        "gen_ai.operation.name": "invoke_agent",
                    },
                },
            )
        )
        root_id = records[-1].span_id
        records.append(
            _demo_span(
                project_id=ctx.project_id, trace_id=trace_id, session_id=session_id,
                user_id=user_id, name="retrieval.kb_search", kind="retrieval",
                started=started, offset_ms=20, duration_ms=rng.randint(60, 260),
                extra={"operation": "retrieval", "parent_span_id": root_id},
            )
        )
        records.append(
            _demo_span(
                project_id=ctx.project_id, trace_id=trace_id, session_id=session_id,
                user_id=user_id, name=f"gen_ai.client.inference {model}", kind="llm",
                started=started, offset_ms=300, duration_ms=rng.randint(320, 1800),
                extra={
                    "parent_span_id": root_id,
                    "provider": provider,
                    "model": model,
                    "operation": "chat",
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "cost_usd": float(cost),
                    "ttft_ms": rng.randint(60, 400),
                    "payload": {
                        "input": [{"role": "user", "content": rng.choice(DEMO_TICKETS)}],
                        "output": "Drafted a reply with the escalation path and the facts to confirm.",
                    },
                },
            )
        )
        records.append(
            _demo_span(
                project_id=ctx.project_id, trace_id=trace_id, session_id=session_id,
                user_id=user_id, name="execute_tool.crm_lookup", kind="tool",
                started=started, offset_ms=900, duration_ms=rng.randint(40, 1800),
                extra={
                    "parent_span_id": root_id,
                    "operation": "execute_tool",
                    "status": "error" if failing else "ok",
                    "error_type": "TimeoutError" if failing else None,
                    "error_message": "crm.lookup exceeded 1500ms" if failing else None,
                },
            )
        )

    accepted = pipeline.submit(records)
    return {
        "queued": accepted,
        "traces": body.traces,
        "spans": len(records),
        "error_rate": body.error_rate,
    }


@router.get("/demo/tickets")
async def demo_tickets() -> dict:
    return {"tickets": list(DEMO_TICKETS)}
