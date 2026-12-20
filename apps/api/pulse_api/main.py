"""FastAPI application factory."""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import ORJSONResponse, PlainTextResponse

from . import __version__
from .config import Settings, get_settings
from .db import init_database
from .errors import install_error_handlers
from .logging import configure_logging, new_request_id, request_id_var

log = logging.getLogger("pulse.api")

METRICS: dict[str, Any] = {
    "requests_total": 0,
    "requests_by_status": {},
    "request_duration_ms_sum": 0.0,
    "started_at": time.time(),
}


def metrics_text() -> str:
    uptime = time.time() - METRICS["started_at"]
    lines = [
        "# HELP pulse_api_uptime_seconds Process uptime.",
        "# TYPE pulse_api_uptime_seconds gauge",
        f"pulse_api_uptime_seconds {uptime:.1f}",
        "# HELP pulse_api_requests_total HTTP requests served.",
        "# TYPE pulse_api_requests_total counter",
        f"pulse_api_requests_total {METRICS['requests_total']}",
        "# HELP pulse_api_request_duration_ms_sum Cumulative request duration.",
        "# TYPE pulse_api_request_duration_ms_sum counter",
        f"pulse_api_request_duration_ms_sum {METRICS['request_duration_ms_sum']:.1f}",
    ]
    for status, count in sorted(METRICS["requests_by_status"].items()):
        lines.append(f'pulse_api_requests_by_status{{status="{status}"}} {count}')
    from .ingest.pipeline import PIPELINE_METRICS

    lines.extend(PIPELINE_METRICS.render())
    return "\n".join(lines) + "\n"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = init_database(settings)
        await db.open()
        app.state.db = db
        app.state.settings = settings
        from .ingest.pipeline import IngestPipeline
        from .stream.bus import StreamBus

        pipeline = IngestPipeline(db, settings)
        await pipeline.start()
        app.state.pipeline = pipeline

        bus = StreamBus(db, settings)
        await bus.start()
        app.state.bus = bus

        async def _notify(batch, traces, sessions) -> None:
            """Publish a compact event per span so the live tail is real, not polled."""
            for span in batch[:25]:
                await bus.publish(
                    {
                        "type": "span",
                        "project_id": span.project_id,
                        "span_id": span.span_id,
                        "trace_id": span.trace_id,
                        "name": span.name,
                        "kind": span.kind,
                        "status": span.status,
                        "model": span.model,
                        "latency_ms": span.latency_ms,
                        "cost_usd": span.cost_usd,
                        "start_time": span.start_time.isoformat() if span.start_time else None,
                    }
                )

        pipeline.set_notifier(_notify)

        log.info("pulse api ready", extra={"env": settings.env, "version": __version__})
        try:
            yield
        finally:
            await bus.stop()
            await pipeline.stop(flush=True)
            await db.close()
            log.info("pulse api stopped")

    app = FastAPI(
        title="PULSE LLMOps API",
        version=__version__,
        description=(
            "OTel-native LLM & agent observability. Ingest OTLP traces, score them, "
            "alert on them, and query them."
        ),
        default_response_class=ORJSONResponse,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id", "Retry-After"],
    )

    @app.middleware("http")
    async def _observe(request: Request, call_next):
        rid = request.headers.get("x-request-id") or new_request_id()
        ctx = request_id_var.set(rid)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            METRICS["requests_total"] += 1
            METRICS["request_duration_ms_sum"] += elapsed_ms
            request_id_var.reset(ctx)
        status = str(response.status_code)
        METRICS["requests_by_status"][status] = METRICS["requests_by_status"].get(status, 0) + 1
        response.headers["x-request-id"] = rid
        response.headers["server-timing"] = f"app;dur={elapsed_ms:.1f}"
        return response

    install_error_handlers(app)

    from .routes import (
        alerts,
        auth,
        datasets,
        evals,
        ingest,
        metrics,
        playground,
        projects,
        prompts,
        providers,
        spans,
        stream,
        system,
        traces,
    )

    for module in (
        system, auth, projects, ingest, spans, traces, metrics, evals, datasets,
        alerts, prompts, playground, providers, stream,
    ):
        app.include_router(module.router)

    @app.get("/metrics", include_in_schema=False)
    async def prometheus() -> PlainTextResponse:
        return PlainTextResponse(metrics_text(), media_type="text/plain; version=0.0.4")

    return app


app = create_app()


def run() -> None:  # console script: pulse-api
    import uvicorn

    s = get_settings()
    uvicorn.run(
        "pulse_api.main:app",
        host=s.host,
        port=s.port,
        log_config=None,
        access_log=False,
        workers=1,
    )


if __name__ == "__main__":
    run()
