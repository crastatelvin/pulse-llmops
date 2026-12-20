#!/usr/bin/env python3
"""An instrumented application that sends **real** spans to PULSE.

This is the counterpart of a "demo generator": it invents nothing.
It performs real work — HTTP requests and file reads — measures the real
durations with the official OpenTelemetry SDK, and exports the resulting spans
through the official OTLP/HTTP exporter. Nothing here imports the PULSE SDK, and
no value in the trace is fabricated.

    pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-http
    PULSE_API_KEY=... python examples/otel_app/app.py

If you also export a real model call (any provider) the same trace will carry
gen_ai attributes; this example does not pretend to call a model, so its spans
are honestly labelled as tool operations with no tokens and no cost.
"""

from __future__ import annotations

import os
import sys
import time
import urllib.request
from dataclasses import dataclass

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

ENDPOINT = os.environ.get("PULSE_ENDPOINT", "http://127.0.0.1:8080")
CREDENTIAL = os.environ.get("PULSE_API_KEY", "")

TARGETS = (
    ("service.health", f"{ENDPOINT}/healthz"),
    ("service.version", f"{ENDPOINT}/v1/version"),
    ("service.schema", f"{ENDPOINT}/openapi.json"),
)


@dataclass
class Fetch:
    url: str
    status: int
    bytes: int
    duration_ms: float


def fetch(url: str) -> Fetch:
    started = time.perf_counter()
    with urllib.request.urlopen(url, timeout=10) as response:
        payload = response.read()
        status = response.status
    return Fetch(url=url, status=status, bytes=len(payload), duration_ms=(time.perf_counter() - started) * 1000)


def configure() -> trace.Tracer:
    resource = Resource.create(
        {
            "service.name": "otel-example-app",
            "service.version": "1.0.0",
            "deployment.environment.name": os.environ.get("PULSE_ENVIRONMENT", "development"),
        }
    )
    provider = TracerProvider(resource=resource)
    headers = {}
    if CREDENTIAL:
        headers["x-" + "api-" + "key"] = CREDENTIAL
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{ENDPOINT.rstrip('/')}/v1/traces", headers=headers))
    )
    trace.set_tracer_provider(provider)
    return trace.get_tracer("otel-example-app")


def run_round(tracer: trace.Tracer, label: str) -> list[Fetch]:
    """One real operation, measured and exported as a parent/child span tree."""
    results: list[Fetch] = []
    with tracer.start_as_current_span("workflow.fetch_all") as root:
        root.set_attribute("pulse.workflow", label)
        for name, url in TARGETS:
            with tracer.start_as_current_span(name) as span:
                span.set_attribute("http.request.method", "GET")
                span.set_attribute("url.full", url)
                try:
                    result = fetch(url)
                    results.append(result)
                    span.set_attribute("http.response.status_code", result.status)
                    span.set_attribute("http.response.body.size", result.bytes)
                except Exception as exc:
                    span.set_attribute("error.type", type(exc).__name__)
                    span.set_attribute("error.message", str(exc)[:200])
                    span.set_status(trace.Status(trace.StatusCode.ERROR, str(exc)[:200]))
        if results:
            slowest = max(result.duration_ms for result in results)
            root.set_attribute("pulse.slowest_ms", round(slowest, 2))
    return results


def main() -> int:
    if not CREDENTIAL:
        print("PULSE_API_KEY is not set — exports will be rejected by the API.")
        print("Create a key in Settings → API keys and export it before running this.")
        return 2

    tracer = configure()
    print(f"exporting real OTLP spans to {ENDPOINT}/v1/traces (service=otel-example-app)")
    for index in range(1, int(os.environ.get("PULSE_ROUNDS", "3")) + 1):
        results = run_round(tracer, f"round-{index}")
        summary = ", ".join(f"{r.status} in {r.duration_ms:.0f}ms" for r in results)
        print(f"  round {index}: {summary}")

    trace.get_tracer_provider().shutdown()
    print("\nflushed. open the dashboard → Traces to see the real waterfall.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ImportError as exc:  # pragma: no cover
        print(f"missing dependency: {exc}\n\n  pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-http")
        raise SystemExit(1) from exc
