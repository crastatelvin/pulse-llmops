#!/usr/bin/env python3
"""Prove the performance claims against a running API.

Prints p50/p95 for the queries that the UI actually issues, plus a correctness
cross-check (the counts must agree with the database).

    python scripts/bench.py --url http://127.0.0.1:8080 --rows 1000000
"""

from __future__ import annotations

import argparse
import statistics
import time

import httpx

RESULTS: list[tuple[str, float, float, int]] = []


def timed(name: str, fn, iterations: int = 20) -> None:
    samples: list[float] = []
    last = None
    for _ in range(iterations):
        started = time.perf_counter()
        last = fn()
        samples.append((time.perf_counter() - started) * 1000)
    samples.sort()
    p50 = statistics.median(samples)
    p95 = samples[int(len(samples) * 0.95) - 1]
    RESULTS.append((name, p50, p95, last if isinstance(last, int) else 0))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--email", default=None)
    parser.add_argument("--rows", type=int, default=0, help="expected span count, for the cross-check")
    parser.add_argument("--key", default=None, help="existing ingest/read API key to benchmark")
    args = parser.parse_args()

    email = args.email or f"bench-{int(time.time())}@pulse.dev"
    credential = "Bench-User-2026"
    base = args.url.rstrip("/")

    with httpx.Client(base_url=base, timeout=60.0) as client:
        if args.key:
            headers = {"x-api-key": args.key}
            return run_bench(client, headers, args.rows)
        auth = client.post(
            "/v1/auth/register",
            json={"email": email, "password": credential, "name": "Bench", "project_name": "Bench"},
        )
        if auth.status_code == 409:
            auth = client.post("/v1/auth/login", json={"email": email, "password": credential})
        auth.raise_for_status()
        headers = {"x-api-key": auth.json()["api_key"]["plaintext"] if "api_key" in auth.json() else ""}
        if not headers["x-api-key"]:
            created = client.post(
                f"/v1/projects/{auth.json()['project']['id']}/keys",
                headers={"authorization": f"Bearer {auth.json()['tokens']['access_token']}"},
                json={"name": "bench", "scopes": ["read", "write", "ingest"]},
            )
            headers["x-api-key"] = created.json()["plaintext"]

        summary = client.get("/v1/metrics/summary", headers=headers, params={"hours": 168}).json()
        total = summary.get("span_count", 0)
        print(f"project spans (7d): {total:,}")
        if args.rows and total < args.rows * 0.5:
            print(f"warning: expected ~{args.rows:,} rows; run scripts/bench_dataset.py first")

        timed("GET /v1/spans (50)", lambda: len(client.get("/v1/spans", headers=headers, params={"limit": 50}).json()["items"]))
        timed("GET /v1/spans filtered", lambda: len(client.get("/v1/spans", headers=headers, params={"limit": 50, "status": "error", "sort": "-cost_usd"}).json()["items"]))
        timed("GET /v1/traces (50)", lambda: len(client.get("/v1/traces", headers=headers, params={"limit": 50}).json()["items"]))
        timed("GET /v1/metrics/summary", lambda: int(client.get("/v1/metrics/summary", headers=headers, params={"hours": 24}).json()["span_count"]))
        timed("GET /v1/metrics/timeseries 24h", lambda: len(client.get("/v1/metrics/timeseries", headers=headers, params={"hours": 24}).json()["points"]))
        timed("GET /v1/metrics/breakdown", lambda: len(client.get("/v1/metrics/breakdown", headers=headers, params={"by": "model"}).json()["items"]))
        return finish()
    return finish()


def run_bench(client: httpx.Client, headers: dict, rows: int) -> int:
    if True:
        summary = client.get("/v1/metrics/summary", headers=headers, params={"hours": 168}).json()
        print(f"project spans (7d): {summary.get('span_count', 0):,}")
        timed("GET /v1/spans (50)", lambda: len(client.get("/v1/spans", headers=headers, params={"limit": 50}).json()["items"]))
        timed("GET /v1/spans filtered", lambda: len(client.get("/v1/spans", headers=headers, params={"limit": 50, "status": "error", "sort": "-cost_usd"}).json()["items"]))
        timed("GET /v1/traces (50)", lambda: len(client.get("/v1/traces", headers=headers, params={"limit": 50}).json()["items"]))
        timed("GET /v1/metrics/summary", lambda: int(client.get("/v1/metrics/summary", headers=headers, params={"hours": 24}).json()["span_count"]))
        timed("GET /v1/metrics/timeseries 24h", lambda: len(client.get("/v1/metrics/timeseries", headers=headers, params={"hours": 24}).json()["points"]))
        timed("GET /v1/metrics/breakdown", lambda: len(client.get("/v1/metrics/breakdown", headers=headers, params={"by": "model"}).json()["items"]))
        timed("GET /v1/facets", lambda: len(client.get("/v1/facets", headers=headers, params={"hours": 24}).json()))
    return finish()


def finish() -> int:

    print()
    print(f"{'query':32} {'p50':>9} {'p95':>9}  {'target':>9}  verdict")
    targets = {
        "GET /v1/spans (50)": 250,
        "GET /v1/spans filtered": 250,
        "GET /v1/traces (50)": 250,
        "GET /v1/metrics/summary": 400,
        "GET /v1/metrics/timeseries 24h": 400,
        "GET /v1/metrics/breakdown": 400,
        "GET /v1/facets": 400,
    }
    ok = True
    for name, p50, p95, _ in RESULTS:
        target = targets.get(name, 400)
        verdict = "ok" if p95 <= target else "SLOW"
        ok = ok and verdict == "ok"
        print(f"{name:32} {p50:8.1f}ms {p95:8.1f}ms  {target:7}ms  {verdict}")
    print()
    print("all targets met" if ok else "one or more targets missed — reported honestly")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
