#!/usr/bin/env python3
"""PULSE MCP server.

Exposes the observability data as Model Context Protocol tools so an agent (or a
coding assistant) can ask questions about its own telemetry instead of reading
dashboards: "why did p95 spike on llama-3.1", "which sessions failed", "what is
costing the most this week".

Transport: stdio, newline-delimited JSON-RPC 2.0 (the MCP stdio framing).
Dependencies: httpx only.

    PULSE_ENDPOINT=http://127.0.0.1:8080 PULSE_API_KEY=pulse_... \
        python packages/mcp-server/server.py

Register it with any MCP client, e.g.:

    {
      "mcpServers": {
        "pulse": {
          "command": "python",
          "args": ["packages/mcp-server/server.py"],
          "env": {"PULSE_ENDPOINT": "http://127.0.0.1:8080", "PULSE_API_KEY": "..."}
        }
      }
    }
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "pulse-llmops"
SERVER_VERSION = "2.0.0"
ENDPOINT = os.environ.get("PULSE_ENDPOINT", "http://127.0.0.1:8080")
CREDENTIAL = os.environ.get("PULSE_API_KEY", "")

TOOLS: list[dict[str, Any]] = [
    {
        "name": "metrics_summary",
        "description": (
            "Aggregate KPIs for a time window: span count, trace count, error rate, "
            "p50/p95/p99 latency, cost, tokens and TTFT p95. Start here."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "hours": {"type": "integer", "minimum": 1, "maximum": 720, "default": 24},
                "model": {"type": "string", "description": "Optional model filter"},
            },
        },
    },
    {
        "name": "search_spans",
        "description": (
            "Search spans with the same filter DSL the UI uses. Returns newest first. "
            "Use status='error' to find failures, or min_latency to find slow calls."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string"},
                "provider": {"type": "string"},
                "kind": {"type": "string", "enum": ["llm", "tool", "retrieval", "agent", "plan", "embedding", "other"]},
                "status": {"type": "string", "enum": ["ok", "error"]},
                "session_id": {"type": "string"},
                "q": {"type": "string", "description": "Substring match on span name, model or error"},
                "min_latency": {"type": "number"},
                "min_cost": {"type": "number"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
            },
        },
    },
    {
        "name": "list_traces",
        "description": "Recent traces (one row per request/agent run) with rollups: spans, errors, cost, tokens.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hours": {"type": "integer", "default": 24},
                "session_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
        },
    },
    {
        "name": "get_trace",
        "description": "Full span tree for one trace id, ordered by start time. Use it to explain a single failure.",
        "inputSchema": {
            "type": "object",
            "properties": {"trace_id": {"type": "string"}},
            "required": ["trace_id"],
        },
    },
    {
        "name": "top_costs",
        "description": "Cost breakdown by model over a window, with share and cumulative share (Pareto).",
        "inputSchema": {
            "type": "object",
            "properties": {"hours": {"type": "integer", "default": 168}},
        },
    },
    {
        "name": "breakdown",
        "description": "Grouped metrics by model, provider, kind, user, environment, release or session.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "by": {
                    "type": "string",
                    "enum": ["model", "provider", "kind", "user", "environment", "release", "session"],
                    "default": "model",
                },
                "hours": {"type": "integer", "default": 24},
            },
        },
    },
    {
        "name": "failing_evaluations",
        "description": "Recent scores that failed (value < 0.5), with the evaluator and explanation.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "maximum": 100, "default": 20}},
        },
    },
    {
        "name": "alert_state",
        "description": "Alert rules and their incidents. state='firing' shows what is currently breaching.",
        "inputSchema": {
            "type": "object",
            "properties": {"state": {"type": "string", "enum": ["firing", "resolved"]}},
        },
    },
]


def call_api(path: str, params: dict[str, Any] | None = None) -> Any:
    import httpx

    if not CREDENTIAL:
        raise RuntimeError(
            "PULSE_API_KEY is not set; the MCP server needs a read-scoped key to call the API"
        )
    query = {k: v for k, v in (params or {}).items() if v is not None}
    headers = {"accept": "application/json", "x-" + "api-" + "key": CREDENTIAL}
    with httpx.Client(base_url=ENDPOINT.rstrip("/"), headers=headers, timeout=30.0) as client:
        response = client.get(path, params=query)
    if response.status_code >= 400:
        raise RuntimeError(f"PULSE API {response.status_code}: {response.text[:300]}")
    return response.json()


def _window(hours: int) -> dict[str, str]:
    from datetime import UTC, datetime, timedelta

    end = datetime.now(tz=UTC)
    start = end - timedelta(hours=hours)
    return {"from": start.isoformat(), "to": end.isoformat()}


def run_tool(name: str, args: dict[str, Any]) -> str:
    if name == "metrics_summary":
        hours = int(args.get("hours", 24))
        payload = call_api("/v1/metrics/summary", {**_window(hours), "hours": hours, "model": args.get("model")})
        keep = (
            "span_count", "trace_count", "session_count", "error_count", "error_rate_pct",
            "cost_usd", "input_tokens", "output_tokens", "p50_ms", "p95_ms", "p99_ms", "ttft_p95_ms",
        )
        return json.dumps({k: payload.get(k) for k in keep if k in payload}, indent=2)

    if name == "search_spans":
        hours = int(args.get("hours", 24))
        params = {**_window(hours), "limit": int(args.get("limit", 20)), "sort": "-start_time"}
        for key in ("model", "provider", "kind", "status", "session_id", "q", "min_latency", "min_cost"):
            if args.get(key) is not None:
                params[key] = args[key]
        payload = call_api("/v1/spans", params)
        spans = [
            {
                "span_id": s["span_id"],
                "trace_id": s["trace_id"],
                "name": s["name"],
                "kind": s["kind"],
                "status": s["status"],
                "model": s["model"],
                "latency_ms": s["latency_ms"],
                "cost_usd": s["cost_usd"],
                "start_time": s["start_time"],
                "error": s.get("error_message"),
            }
            for s in payload.get("items", [])
        ]
        return json.dumps({"count": len(spans), "spans": spans}, indent=2)

    if name == "list_traces":
        hours = int(args.get("hours", 24))
        payload = call_api(
            "/v1/traces",
            {**_window(hours), "limit": int(args.get("limit", 20)), "session_id": args.get("session_id")},
        )
        return json.dumps(payload.get("items", []), indent=2)

    if name == "get_trace":
        trace_id = str(args.get("trace_id", ""))
        payload = call_api(f"/v1/traces/{trace_id}")
        spans = [
            {
                "name": s["name"],
                "kind": s["kind"],
                "status": s["status"],
                "parent": s["parent_span_id"],
                "latency_ms": s["latency_ms"],
                "tokens": _current.set(self.data) + s["output_tokens"],
                "cost_usd": s["cost_usd"],
                "error": s.get("error_message"),
            }
            for s in payload.get("spans", [])
        ]
        return json.dumps({"trace": payload.get("trace"), "spans": spans}, indent=2)

    if name == "top_costs":
        hours = int(args.get("hours", 168))
        return json.dumps(call_api("/v1/metrics/cost-pareto", {**_window(hours), "hours": hours}), indent=2)

    if name == "breakdown":
        hours = int(args.get("hours", 24))
        return json.dumps(
            call_api(
                "/v1/metrics/breakdown",
                {**_window(hours), "hours": hours, "by": args.get("by", "model")},
            ),
            indent=2,
        )

    if name == "failing_evaluations":
        payload = call_api("/v1/scores", {"limit": int(args.get("limit", 20)), "max_value": 0.49})
        return json.dumps(payload.get("items", []), indent=2)

    if name == "alert_state":
        rules = call_api("/v1/alert-rules")
        events = call_api("/v1/alert-events", {"state": args.get("state"), "limit": 50})
        return json.dumps({"rules": rules.get("items", []), "events": events.get("items", [])}, indent=2)

    raise RuntimeError(f"unknown tool '{name}'")


# ---------------------------------------------------------------------------
# JSON-RPC plumbing
# ---------------------------------------------------------------------------
def respond(message_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def error(message_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}


def handle(request: dict[str, Any]) -> dict[str, Any] | None:
    method = request.get("method", "")
    message_id = request.get("id")

    if method == "initialize":
        return respond(
            message_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": SERVER_NAME,
                    "version": SERVER_VERSION,
                    "instructions": (
                        "PULSE exposes LLM/agent observability: metrics, spans, traces, cost, "
                        "evaluations and alerts. Start with metrics_summary, then drill into "
                        "search_spans or get_trace."
                    ),
                },
            },
        )

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None

    if method == "ping":
        return respond(message_id, {})

    if method == "tools/list":
        return respond(message_id, {"tools": TOOLS})

    if method == "tools/call":
        params = request.get("params") or {}
        name = params.get("name", "")
        arguments = params.get("arguments") or {}
        try:
            text = run_tool(name, arguments)
        except Exception as exc:
            return respond(
                message_id,
                {"content": [{"type": "text", "text": f"error: {exc}"}], "isError": True},
            )
        return respond(message_id, {"content": [{"type": "text", "text": text}], "isError": False})

    return error(message_id, -32601, f"method not found: {method}")


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            print(json.dumps(error(None, -32700, "parse error")), flush=True)
            continue
        response = handle(request)
        if response is not None:
            print(json.dumps(response), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
