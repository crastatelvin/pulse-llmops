"""Ingestion endpoints: OTLP/HTTP, native batch, external scores."""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import ORJSONResponse
from pydantic import BaseModel, Field

from ..deps import Ctx, get_ctx
from ..errors import bad_request, too_many
from ..ingest.native import IngestBatch, map_native
from ..otlp import json as otlp_json
from ..otlp import protobuf as otlp_protobuf
from ..otlp.mapper import map_span

router = APIRouter(prefix="/v1", tags=["ingest"])
log = logging.getLogger("pulse.ingest")

_project_cache: dict[str, tuple[float, dict[str, Any]]] = {}
CACHE_TTL_S = 30.0


async def project_policy(ctx: Ctx) -> dict[str, Any]:
    cached = _project_cache.get(ctx.project_id)
    now = time.monotonic()
    if cached and now - cached[0] < CACHE_TTL_S:
        return cached[1]
    row = await ctx.db.fetchone(
        "SELECT capture_mode, pii_policy, name FROM projects WHERE id = %s::uuid",
        (ctx.project_id,),
    )
    policy = {
        "capture_mode": (row or {}).get("capture_mode", ctx.settings.capture_mode_default),
        "pii_policy": (row or {}).get("pii_policy", ctx.settings.pii_policy_default),
    }
    _project_cache[ctx.project_id] = (now, policy)
    return policy


def _otlp_response(rejected: int, message: str = "") -> ORJSONResponse:
    body: dict[str, Any] = {}
    if rejected:
        body["partialSuccess"] = {"rejectedSpans": rejected, "errorMessage": message[:512]}
    return ORJSONResponse(body, status_code=200)


@router.post("/traces")
async def ingest_otlp(request: Request, ctx: Ctx = Depends(get_ctx)) -> ORJSONResponse:
    """OTLP/HTTP trace export. Accepts ``application/x-protobuf`` and JSON."""
    ctx.principal.require("ingest")
    body = await request.body()
    if not body:
        raise bad_request("Empty body")
    if len(body) > ctx.settings.ingest_max_body_bytes:
        raise bad_request(
            f"Body exceeds {ctx.settings.ingest_max_body_bytes} bytes; split the export"
        )

    content_type = (request.headers.get("content-type") or "").lower()
    try:
        if "json" in content_type:
            raw_spans, rejected_reasons = otlp_json.decode(body)
        else:
            raw_spans, rejected_reasons = otlp_protobuf.decode(body)
    except Exception as exc:
        raise bad_request(f"Could not decode OTLP payload: {exc}") from exc

    policy = await project_policy(ctx)
    records = []
    for raw in raw_spans:
        record = map_span(
            raw,
            project_id=ctx.project_id,
            capture_mode=policy["capture_mode"],
            pii_policy=policy["pii_policy"],
        )
        if record is None:
            rejected_reasons.append("unmappable span")
        else:
            records.append(record)

    if not records:
        return _otlp_response(len(rejected_reasons), "; ".join(set(rejected_reasons)))

    accepted = request.app.state.pipeline.submit(records)
    if not accepted:
        raise too_many("Ingest queue is saturated; retry shortly", retry_after=2)
    return _otlp_response(len(rejected_reasons), "; ".join(set(rejected_reasons)))


@router.post("/ingest", status_code=202)
async def ingest_native(
    request: Request, body: IngestBatch, ctx: Ctx = Depends(get_ctx)
) -> ORJSONResponse:
    """Native batched ingestion used by the PULSE SDKs."""
    ctx.principal.require("ingest")
    policy = await project_policy(ctx)
    records = [
        map_native(
            span,
            project_id=ctx.project_id,
            capture_mode=policy["capture_mode"],
            pii_policy=policy["pii_policy"],
        )
        for span in body.spans
    ]
    accepted = request.app.state.pipeline.submit(records)
    if not accepted:
        raise too_many("Ingest queue is saturated; retry shortly", retry_after=2)
    return ORJSONResponse(
        {
            "accepted": len(records),
            "sdk": body.sdk,
            "idempotency_key": request.headers.get("idempotency-key"),
        },
        status_code=202,
    )


class ScoreIn(BaseModel):
    span_id: str
    trace_id: str | None = None
    name: str = Field(default="external", max_length=120)
    value: float
    label: str | None = None
    explanation: str | None = None
    source: str = "api"


@router.post("/scores", status_code=201)
async def post_score(body: ScoreIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    """Attach an external evaluation result to a span."""
    ctx.principal.require("write")
    evaluator = await ctx.db.fetchone(
        "SELECT id::text FROM evaluators WHERE project_id = %s::uuid AND name = %s",
        (ctx.project_id, body.name),
    )
    if evaluator is None:
        evaluator = await ctx.db.fetchone(
            """INSERT INTO evaluators (project_id, name, kind, config)
               VALUES (%s::uuid, %s, 'deterministic', '{"external": true}'::jsonb)
               ON CONFLICT (project_id, name) DO UPDATE SET name = EXCLUDED.name
               RETURNING id::text""",
            (ctx.project_id, body.name),
        )
    row = await ctx.db.fetchone(
        """INSERT INTO scores (project_id, span_id, trace_id, evaluator_id, value, label,
                               explanation, source)
           VALUES (%s::uuid, %s, %s, %s::uuid, %s, %s, %s, 'api')
           RETURNING id""",
        (
            ctx.project_id,
            body.span_id,
            body.trace_id,
            (evaluator or {}).get("id"),
            body.value,
            body.label,
            body.explanation,
        ),
    )
    return {"id": (row or {}).get("id"), "ok": True}
