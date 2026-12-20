#!/usr/bin/env python3
"""End-to-end demo: a tiny agent app instrumented with the PULSE SDK.

Runs against a live PULSE server and produces a real nested trace:

    agent.support_workflow
      ├─ retrieval.kb_search
      ├─ gen_ai.client.inference
      └─ tool.crm_lookup

    PULSE_ENDPOINT=http://127.0.0.1:8080 PULSE_API_KEY=pulse_... \
        python examples/sdk_demo.py

With no API key it runs in disabled mode, so it is safe to execute anywhere.
"""

from __future__ import annotations

import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "packages", "sdk-py"))

import pulse  # noqa: E402

TICKETS = (
    "My login link expired immediately after I received it.",
    "The invoice on my dashboard does not match the emailed receipt.",
    "What is the ETA on the API latency fix from this morning?",
)


@pulse.observe(name="retrieval.kb_search", kind="retrieval")
def search_knowledge_base(query: str) -> list[str]:
    time.sleep(random.uniform(0.02, 0.08))
    return [f"kb://{query.split()[0].lower()}/article-{random.randint(100, 999)}"]


@pulse.observe(name="tool.crm_lookup", kind="tool")
def lookup_customer(ticket: str) -> dict:
    time.sleep(random.uniform(0.01, 0.05))
    return {"plan": random.choice(["free", "team", "enterprise"]), "open_tickets": random.randint(0, 4)}


def call_model(prompt: str, context: list[str]) -> str:
    """Stand-in for a provider call, recorded with realistic usage."""
    model = "llama-3.1-8b-instant"
    with pulse.span("gen_ai.client.inference", kind="llm", provider="groq", model=model, operation="chat", input=prompt) as span:
        time.sleep(random.uniform(0.05, 0.2))
        answer = (
            "Drafted reply: thank you for the detail. "
            f"Based on {len(context)} knowledge-base article(s), here is the fix and the escalation path."
        )
        span.record_usage(
            input_tokens=len(prompt) // 4,
            output_tokens=len(answer) // 4,
            output=answer,
            ttft_ms=random.randint(60, 180),
        )
        return answer


@pulse.observe(name="agent.support_workflow", kind="agent")
def handle_ticket(ticket: str) -> str:
    context = search_knowledge_base(ticket)
    customer = lookup_customer(ticket)
    answer = call_model(ticket, context)
    current = pulse.current_span()  # SpanData, not the Span wrapper
    if current is not None:
        current.attributes["crm.plan"] = customer["plan"]
        current.attributes["kb.articles"] = len(context)
    return answer


def main() -> int:
    client = pulse.init()
    endpoint = os.environ.get("PULSE_ENDPOINT", "http://127.0.0.1:8080")
    if client.disabled:
        print("PULSE_API_KEY is not set — running in disabled mode (no spans will be sent)")
    else:
        print(f"sending spans to {endpoint}")

    for index, ticket in enumerate(TICKETS, start=1):
        answer = handle_ticket(ticket)
        print(f"{index}. {ticket[:52]:<52} -> {answer[:60]}…")

    sent = pulse.flush()
    pulse.shutdown()
    print(f"\nflushed {sent} spans · sent={client.sent} dropped={client.dropped}")
    if not client.disabled:
        print(f"open {endpoint} → Traces to see the waterfall")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
