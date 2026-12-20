"""Liveness, readiness and version."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import ORJSONResponse

from .. import __version__
from ..config import Settings, get_settings
from ..db import Database
from ..deps import get_database
from ..otlp.mapper import SEMCONV_GENAI_VERSION

router = APIRouter(tags=["system"])


@router.get("/healthz", include_in_schema=False)
async def healthz() -> dict:
    return {"status": "ok"}


@router.get("/readyz", include_in_schema=False)
async def readyz(db: Database = Depends(get_database)) -> ORJSONResponse:
    try:
        info = await db.ping()
    except Exception as exc:
        return ORJSONResponse(
            {"status": "unavailable", "reason": f"database: {exc}"}, status_code=503
        )
    queue_depth = await db.queue_depth()
    migrated = bool(info.get("migrated"))
    healthy = migrated
    body = {
        "status": "ready" if healthy else "unavailable",
        "database": {"migrated": migrated, "connections": info.get("conns")},
        "queue_depth": queue_depth,
        "checks": {"database": "ok" if healthy else "missing_schema"},
    }
    return ORJSONResponse(body, status_code=200 if healthy else 503)


@router.get("/v1/version")
async def version(settings: Settings = Depends(get_settings)) -> dict:
    from .. import providers as registry

    return {
        "service": "pulse",
        "version": __version__,
        "semconv_genai": SEMCONV_GENAI_VERSION,
        "env": settings.env,
        "provider": registry.describe(settings),
        "capabilities": {
            "otlp_protobuf": True,
            "otlp_json": True,
            "native_batch": True,
            "sse": True,
            "evals": True,
            "alerts": True,
            "semantic_search": True,
            "mcp": True,
        },
    }
