#!/usr/bin/env python3
"""Exercise the MCP server over stdio, exactly as a client would.

    PULSE_API_KEY=... python packages/mcp-server/smoke.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE / "server.py"


def run(requests: list[dict]) -> list[dict]:
    payload = "\n".join(json.dumps(request) for request in requests) + "\n"
    result = subprocess.run(
        [sys.executable, str(SERVER)],
        input=payload,
        capture_output=True,
        text=True,
        env={**os.environ},
        timeout=60,
    )
    if result.returncode != 0:
        raise SystemExit(f"server exited {result.returncode}: {result.stderr[:600]}")
    return [json.loads(line) for line in result.stdout.strip().splitlines() if line.strip()]


def main() -> int:
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, ok, detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    responses = run(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "metrics_summary", "arguments": {"hours": 168}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "search_spans", "arguments": {"limit": 3}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "top_costs", "arguments": {"hours": 168}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "does_not_exist", "arguments": {}}},
        ]
    )

    by_id = {response.get("id"): response for response in responses}

    init = by_id.get(1, {}).get("result", {})
    check("initialize", init.get("protocolVersion") == "2024-11-05" and "tools" in init.get("capabilities", {}))

    tools = by_id.get(2, {}).get("result", {}).get("tools", [])
    names = {tool["name"] for tool in tools}
    check("tools/list exposes 8 tools", len(tools) == 8, ", ".join(sorted(names)))
    check(
        "every tool has an input schema",
        all("inputSchema" in tool and tool["inputSchema"].get("type") == "object" for tool in tools),
    )

    summary = by_id.get(3, {}).get("result", {})
    text = (summary.get("content") or [{}])[0].get("text", "")
    parsed = {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        pass
    check("metrics_summary returns JSON", "span_count" in parsed, f"spans={parsed.get('span_count')}")

    spans_call = by_id.get(4, {}).get("result", {})
    spans_text = (spans_call.get("content") or [{}])[0].get("text", "")
    check("search_spans returns spans", '"spans"' in spans_text, spans_text[:80].replace("\n", " "))

    costs = by_id.get(5, {}).get("result", {})
    check("top_costs returns a pareto", "total_cost_usd" in (costs.get("content") or [{}])[0].get("text", ""))

    unknown = by_id.get(6, {}).get("result", {})
    check("unknown tool is an error, not a crash", unknown.get("isError") is True)

    failed = [name for name, ok, _ in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
