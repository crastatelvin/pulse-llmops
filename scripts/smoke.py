#!/usr/bin/env python3
"""End-to-end smoke test against a running PULSE API.

Exercises the real HTTP surface in the order a user would: register → ingest
(OTLP JSON + native batch) → query → real ingest → playground → evaluator →
metrics → alert rule → stream. Prints one line per step and exits non-zero on
the first failure.

    python scripts/smoke.py --url http://127.0.0.1:8080
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx

PASS, FAIL = "\033[32mPASS\033[0m", "\033[31mFAIL\033[0m"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(f"  [{PASS if ok else FAIL}] {name}" + (f" — {detail}" if detail else ""))
    return ok


def otlp_payload() -> dict:
    """A realistic OTLP/JSON trace with GenAI semconv v0.1.0 attributes."""
    now = datetime.now(tz=UTC)
    start_ns = int(now.timestamp() * 1e9)
    end_ns = int((now + timedelta(milliseconds=820)).timestamp() * 1e9)
    trace_id = uuid.uuid4().hex
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "smoke-app"}},
                        {"key": "deployment.environment.name", "value": {"stringValue": "test"}},
                        {"key": "service.version", "value": {"stringValue": "1.4.2"}},
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "smoke"},
                        "spans": [
                            {
                                "traceId": trace_id,
                                "spanId": uuid.uuid4().hex[:16],
                                "name": "gen_ai.client.inference",
                                "kind": 3,
                                "startTimeUnixNano": str(start_ns),
                                "endTimeUnixNano": str(end_ns),
                                "status": {"code": "STATUS_CODE_OK"},
                                "attributes": [
                                    {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
                                    {"key": "gen_ai.provider.name", "value": {"stringValue": "groq"}},
                                    {
                                        "key": "gen_ai.request.model",
                                        "value": {"stringValue": "llama-3.1-8b-instant"},
                                    },
                                    {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "412"}},
                                    {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "128"}},
                                    {"key": "session.id", "value": {"stringValue": "smoke-session"}},
                                    {"key": "user.id", "value": {"stringValue": "smoke-user"}},
                                    {
                                        "key": "gen_ai.input.messages",
                                        "value": {
                                            "stringValue": "Customer: my login link expired. Contact me at alice@example.com"
                                        },
                                    },
                                    {"key": "gen_ai.output.messages", "value": {"stringValue": "Sent a fresh link."}},
                                ],
                            },
                            {
                                "traceId": trace_id,
                                "spanId": uuid.uuid4().hex[:16],
                                "name": "execute_tool.crm_lookup",
                                "kind": 3,
                                "startTimeUnixNano": str(start_ns + 100_000_000),
                                "endTimeUnixNano": str(start_ns + 250_000_000),
                                "status": {"code": "STATUS_CODE_ERROR"},
                                "attributes": [
                                    {"key": "gen_ai.operation.name", "value": {"stringValue": "execute_tool"}},
                                    {"key": "gen_ai.tool.name", "value": {"stringValue": "crm_lookup"}},
                                    {"key": "error.type", "value": {"stringValue": "TimeoutError"}},
                                ],
                            },
                        ],
                    }
                ],
            }
        ]
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    email = f"smoke-{int(time.time())}@pulse.dev"

    with httpx.Client(base_url=base, timeout=30.0) as client:
        print("auth")
        r = client.post(
            "/v1/auth/register",
            json={"email": email, "password": "SmokeTest-2026", "name": "Smoke", "project_name": "Smoke"},
        )
        if not check("register", r.status_code == 201, f"HTTP {r.status_code} {r.text[:120]}"):
            return 1
        body = r.json()
        key = body["api_key"]["plaintext"]
        access = body["tokens"]["access_token"]
        project_id = body["project"]["id"]
        headers = {"x-api-key": key}

        r = client.get("/v1/auth/me", headers={"authorization": f"Bearer {access}"})
        check("me (jwt)", r.status_code == 200 and r.json()["role"] == "owner")

        print("ingest")
        payload = otlp_payload()
        r = client.post(
            "/v1/traces",
            content=json.dumps(payload).encode(),
            headers={**headers, "content-type": "application/json"},
        )
        check("otlp json accepted", r.status_code == 200, r.text[:120])

        r = client.post(
            "/v1/ingest",
            headers=headers,
            json={
                "sdk": "smoke",
                "spans": [
                    {
                        "trace_id": uuid.uuid4().hex,
                        "span_id": uuid.uuid4().hex[:16],
                        "name": "native.sample",
                        "kind": "llm",
                        "provider": "openai",
                        "model": "gpt-4o-mini",
                        "input_tokens": 1000,
                        "output_tokens": 500,
                        "duration_ms": 640,
                        "input": "hello",
                        "output": "hi there",
                    }
                ],
            },
        )
        check("native batch accepted", r.status_code == 202, r.text[:120])

        r = client.post(
            "/v1/ingest",
            headers={"x-api-key": "pulse_deadbeef_invalid"},
            json={"spans": []},
        )
        check("bad key rejected", r.status_code == 401, f"HTTP {r.status_code}")

        time.sleep(0.6)  # let the batcher flush

        print("query")
        r = client.get("/v1/spans", headers=headers, params={"limit": 10})
        spans = r.json().get("items", [])
        check("span list", r.status_code == 200 and len(spans) >= 2, f"{len(spans)} spans")

        by_name = {s["name"]: s for s in spans}
        llm = by_name.get("gen_ai.client.inference", {})
        check(
            "gen_ai mapping",
            llm.get("model") == "llama-3.1-8b-instant"
            and llm.get("input_tokens") == 412
            and llm.get("output_tokens") == 128,
            f"model={llm.get('model')} in={llm.get('input_tokens')} out={llm.get('output_tokens')}",
        )
        check("server-side cost > 0", float(llm.get("cost_usd") or 0) > 0, f"${llm.get('cost_usd')}")
        check("kind inference", llm.get("kind") == "llm" and by_name.get("execute_tool.crm_lookup", {}).get("kind") == "tool")
        check("error status mapped", by_name.get("execute_tool.crm_lookup", {}).get("status") == "error")

        if spans:
            span_id = spans[0]["span_id"]
            r = client.get(f"/v1/spans/{span_id}", headers=headers)
            check("span detail", r.status_code == 200)
            r = client.get(f"/v1/spans/{span_id}/payload", headers=headers)
            payload_body = r.json() if r.status_code == 200 else {}
            redacted = "alice@example.com" not in json.dumps(payload_body)
            check("PII redaction", r.status_code == 200 and redacted, "email removed from payload")

        r = client.get("/v1/traces", headers=headers)
        check("trace rollup", r.status_code == 200 and len(r.json().get("items", [])) >= 1)

        r = client.get("/v1/facets", headers=headers)
        check("facets", r.status_code == 200 and "model" in r.json())

        print("metrics")
        r = client.get("/v1/metrics/summary", headers=headers, params={"hours": 24})
        summary = r.json()
        check(
            "summary",
            r.status_code == 200 and summary["span_count"] >= 2,
            f"spans={summary.get('span_count')} p95={summary.get('p95_ms')} cost={summary.get('cost_usd')}",
        )
        r = client.get("/v1/metrics/timeseries", headers=headers, params={"hours": 6})
        check("timeseries gap-filled", r.status_code == 200 and len(r.json()["points"]) > 0)
        r = client.get("/v1/metrics/cost-pareto", headers=headers)
        check("cost pareto", r.status_code == 200 and "items" in r.json())
        r = client.get("/v1/metrics/prices", headers=headers)
        check("price table", r.status_code == 200 and len(r.json()["per_million_tokens"]) > 10)

        print("ingest + playground")
        # Nothing is generated for you: ingest a real OTel-shaped span and prove
        # it comes back out of the query API.
        r = client.post(
            "/v1/ingest",
            headers=headers,
            json={
                "spans": [
                    {
                        "trace_id": uuid.uuid4().hex,
                        "span_id": uuid.uuid4().hex[:16],
                        "name": "smoke.real_ingest",
                        "kind": "tool",
                        "duration_ms": 42,
                        "attributes": {"pulse.source": "smoke"},
                    }
                ]
            },
        )
        check("native ingest accepted", r.status_code == 202, r.text[:120])
        time.sleep(0.6)

        r = client.post(
            "/v1/playground/compare",
            headers=headers,
            json={"prompt": "Summarise the incident", "models": ["llama-3.1-8b-instant", "llama-3.3-70b-versatile"]},
        )
        body = r.json()
        if r.status_code == 503:
            # No provider in this environment: the API must say so and name the fix.
            check(
                "playground reports a missing provider honestly",
                "PULSE_GROQ_API_KEY" in str(body.get("detail")),
                str(body.get("title")),
            )
        else:
            compare = body.get("results", [])
            check(
                "playground compare",
                r.status_code == 200 and len(compare) == 2,
                compare[0]["output"][:40] if compare else "",
            )

        print("evals")
        r = client.post(
            "/v1/evaluators",
            headers=headers,
            json={
                "name": "latency-budget",
                "kind": "deterministic",
                "config": {"checker": "max_latency", "value": 2000},
                "sampling_bp": 10000,
            },
        )
        evaluator = r.json()
        ok = check("create evaluator", r.status_code == 201 and bool(evaluator.get("id")), r.text[:120])
        if not ok:
            return 1
        r = client.post(f"/v1/evaluators/{evaluator['id']}/run", headers=headers)
        report = r.json()
        check("run evaluator", r.status_code == 200 and report.get("judged", 0) > 0, json.dumps(report)[:160])
        r = client.get("/v1/scores", headers=headers)
        check("scores stored", r.status_code == 200 and len(r.json()["items"]) > 0)

        r = client.post(
            "/v1/evaluators",
            headers=headers,
            json={
                "name": "judge-relevance",
                "kind": "llm_judge",
                "config": {"rubric": "The reply must be specific and actionable."},
                "sampling_bp": 10000,
            },
        )
        judge_eval = r.json()
        r = client.post(f"/v1/evaluators/{judge_eval['id']}/run", headers=headers, params={"limit": 3})
        report = r.json()
        if report.get("provider_error"):
            check(
                "llm judge reports a missing provider",
                "PULSE_GROQ_API_KEY" in report["provider_error"],
                report["provider_error"][:60],
            )
        else:
            check(
                "llm judge run",
                r.status_code == 200 and report.get("judged", 0) > 0,
                f"judged={report.get('judged')} provider={report.get('provider')}",
            )
            r = client.get("/v1/spans", headers=headers, params={"name": "judge", "limit": 5})
            judge_spans = r.json()["items"]
            check("judge call traced", len(judge_spans) > 0, f"{len(judge_spans)} judge spans")

        print("alerts")
        r = client.post(
            "/v1/alert-rules",
            headers=headers,
            json={
                "name": "slow p95",
                "metric": "p95_latency_ms",
                "comparator": "gt",
                "threshold": 1,
                "window_s": 3600,
                "min_count": 1,
            },
        )
        rule = r.json()
        check("create rule", r.status_code == 201, r.text[:120])
        r = client.post("/v1/alerts/evaluate", headers=headers)
        transitions = r.json().get("transitions", [])
        check("alert fires", r.status_code == 200 and len(transitions) > 0, f"{len(transitions)} transitions")
        r = client.post("/v1/alerts/evaluate", headers=headers)
        check("dedup (no second event)", len(r.json().get("transitions", [])) == 0, "second pass is quiet")
        r = client.get("/v1/alert-events", headers=headers)
        events = r.json()["items"]
        check("event recorded", len(events) >= 1, f"{len(events)} events")
        if events:
            r = client.post(f"/v1/alert-events/{events[0]['id']}/resolve", headers=headers)
            check("manual resolve", r.status_code == 200 and r.json()["state"] == "resolved")

        print("prompts")
        r = client.post("/v1/prompts", headers=headers, json={"name": "support-reply"})
        prompt = r.json()
        r = client.post(
            f"/v1/prompts/{prompt['id']}/versions",
            headers=headers,
            json={
                "messages": [
                    {"role": "system", "content": "You are a support agent for {{product}}."},
                    {"role": "user", "content": "{{input}}"},
                ],
                "commit_message": "first",
            },
        )
        version = r.json()
        check("prompt version", r.status_code == 201 and version.get("version") == 1)
        r = client.post(
            f"/v1/prompts/{prompt['id']}/run",
            headers=headers,
            json={"inputs": {"product": "PULSE", "input": "Where is my invoice?"}},
        )
        body = r.json()
        if r.status_code == 503:
            check(
                "prompt run reports a missing provider",
                "PULSE_GROQ_API_KEY" in str(body.get("detail")),
                str(body.get("title")),
            )
        else:
            check("prompt run", r.status_code == 200 and "PULSE" in json.dumps(body["rendered_messages"]))

        print("stream")
        try:
            with client.stream("GET", "/v1/stream", headers=headers, params={"types": "span"}) as s:
                check("sse opens", s.status_code == 200 and "text/event-stream" in s.headers.get("content-type", ""))
        except Exception as exc:  # pragma: no cover
            check("sse opens", False, str(exc)[:120])

    failed = [r for r in results if not r[1]]
    print()
    print(f"{len(results) - len(failed)}/{len(results)} checks passed")
    if failed:
        for name, _ok, detail in failed:
            print(f"  failed: {name} {detail}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
