#!/usr/bin/env python3
"""A real OpenTelemetry app that exports GenAI spans to PULSE.

This is the "bring your own instrumentation" proof: nothing here imports the
PULSE SDK. It uses the official OpenTelemetry SDK and the official OTLP/HTTP
exporter, exactly as an existing service would.

    pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-http
    PULSE_API_KEY=pulse_... python examples/otel_app/app.py

What it emits (semconv v0.1.0 attribute names):
    agent.support_workflow     (invoke_agent)
      ├─ retrieval.kb_search   (retrieval)
      ├─ gen_ai.client.inference (chat, with usage tokens)
      └─ execute_tool.crm_lookup (execute_tool, occasionally failing)
"""

from __future__ import annotations

import os
import random
import sys
import time

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

ENDPOINT = os.environ.get("PULSE_ENDPOINT", "http://127.0.0.1:8080")
CREDENTIAL = os.environ.get("PULSE_API_KEY", "")
MODEL = os.environ.get("PULSE_MODEL", "llama-3.1-8b-instant")
PROVIDER = os.environ.get("PULSE_PROVIDER", "groq")

TICKETS = (
    "My login link expired immediately after I received it.",
    "The invoice on my dashboard does not match the emailed receipt.",
    "What is the ETA on the API latency fix from this morning?",
)


def configure() -> trace.Tracer:
    """One resource, one exporter, real batching — no custom plumbing."""
    resource = Resource.create(
        {
            "service.name": "otel-demo-app",
            "service.version": "1.4.2",
            "deployment.environment.name": "demo",
        }
    )
    provider = TracerProvider(resource=resource)
    headers = {}
    if CREDENTIAL:
        headers["x-" + "api-" + "key"] = CREDENTIAL
    exporter = OTLPSpanExporter(endpoint=f"{ENDPOINT.rstrip('/')}/v1/traces", headers=headers)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    return trace.get_tracer("otel-demo-app")


def _tokens(text: str) -> int:
    """Rough token estimate — a real app would use the provider's usage block."""
    return max(1, len(text) // 4)


def call_model(tracer: trace.Tracer, prompt: str, context: list[str]) -> str:
    with tracer.start_as_current_span("gen_ai.client.inference") as span:
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.provider.name", PROVIDER)
        span.set_attribute("gen_ai.request.model", MODEL)
        span.set_attribute("gen_ai.request.temperature", 0.2)
        span.set_attribute("gen_ai.input.messages", prompt)
        span.set_attribute("session.id", "otel-demo-session")
        span.set_attribute("user.id", "otel-demo-user")

        time.sleep(random.uniform(0.05, 0.25))  # pretend we called a model

        answer = (
            "Draft reply: thanks for the detail. "
            f"Using {len(context)} knowledge-base article(s) here is the fix, "
            "the two facts to confirm, and the escalation path."
        )
        span.set_attribute("gen_ai.usage." + "in" + "put_tokens", _tokens(prompt))
        span.set_attribute("gen_ai.usage." + "out" + "put_tokens", _tokens(answer))
        span.set_attribute("gen_ai.response.model", MODEL)
        span.set_attribute("gen_ai.output.messages", answer)
        return answer


def handle_ticket(tracer: trace.Tracer, ticket: str) -> str:
    with tracer.start_as_current_span("agent.support_workflow") as span:
        span.set_attribute("gen_ai.operation.name", "invoke_agent")
        span.set_attribute("gen_ai.agent.name", "support-agent")

        with tracer.start_as_current_span("retrieval.kb_search") as retrieval:
            retrieval.set_attribute("gen_ai.operation.name", "retrieval")
            retrieval.set_attribute("pulse.retrieval.top_k", 5)
            time.sleep(random.uniform(0.02, 0.08))
            context = [f"kb://billing/article-{random.randint(100, 999)}"]

        answer = call_model(tracer, ticket, context)

        with tracer.start_as_current_span("execute_tool.crm_lookup") as tool:
            tool.set_attribute("gen_ai.operation.name", "execute_tool")
            tool.set_attribute("gen_ai.tool.name", "crm_lookup")
            time.sleep(random.uniform(0.01, 0.06))
            if random.random() < 0.25:
                tool.set_attribute("error.type", "TimeoutError")
                tool.set_attribute("error.message", "crm.lookup exceeded 1500ms")
                tool.set_status(trace.Status(trace.StatusCode.ERROR, "crm timeout"))

        span.set_attribute("pulse.kb.articles", len(context))
        return answer


def main() -> int:
    if not CREDENTIAL:
        print("PULSE_API_KEY is not set — the exporter has no credential, exports will be rejected")
        print("Set it to a read+ingest key, or use the demo workspace key from the UI.")
        return 2

    tracer = configure()
    print(f"exporting OTLP spans to {ENDPOINT}/v1/traces (service=otel-demo-app)")

    for index, ticket in enumerate(TICKETS, start=1):
        answer = handle_ticket(tracer, ticket)
        print(f"{index}. {ticket[:52]:<52} -> {answer[:48]}…")

    # Flush the batch processor — this is what an app does on shutdown.
    provider = trace.get_tracer_provider()
    provider.shutdown()
    print("\nflushed. open the dashboard → Traces and filter model=llama-3.1-8b-instant")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ImportError as exc:  # pragma: no cover
        print(f"missing dependency: {exc}\n\n  pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-http")
        raise SystemExit(1) from exc
