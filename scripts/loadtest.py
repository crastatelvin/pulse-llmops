#!/usr/bin/env python3
"""Ingest load test.

Pushes batches of spans at the HTTP ingest endpoint from several concurrent
workers, then **verifies against the database** that every accepted span was
actually persisted. Throughput without a loss check proves nothing.

    python scripts/loadtest.py --spans 20000 --concurrency 16
    python scripts/loadtest.py --key pulse_... --spans 50000

Exit code is non-zero if spans are lost or throughput misses the target.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
import uuid
from datetime import UTC, datetime

import httpx

MODELS = ("llama-3.1-8b-instant", "llama-3.3-70b-versatile", "gpt-4o-mini")


def make_batch(size: int, sequence: int) -> list[dict]:
    now = datetime.now(tz=UTC)
    spans = []
    for index in range(size):
        spans.append(
            {
                "trace_id": uuid.uuid4().hex,
                "span_id": uuid.uuid4().hex[:16],
                "name": "load.test.inference",
                "kind": "llm",
                "provider": "groq",
                "model": MODELS[(sequence + index) % len(MODELS)],
                "input_tokens": 120,
                "output_tokens": 40,
                "duration_ms": 250,
                "start_time": now.isoformat(),
                "environment": "loadtest",
                "input": {"role": "user", "content": "load test"},
                "output": {"role": "assistant", "content": "acknowledged"},
            }
        )
    return spans


async def worker(
    client: httpx.AsyncClient,
    batches: list[list[dict]],
    stats: dict,
    lock: asyncio.Lock,
) -> None:
    for batch in batches:
        started = time.perf_counter()
        try:
            response = await client.post("/v1/ingest", json={"spans": batch, "sdk": "loadtest"})
        except Exception as exc:
            async with lock:
                stats["errors"] += 1
                stats["error_sample"] = str(exc)[:160]
            continue
        elapsed_ms = (time.perf_counter() - started) * 1000
        async with lock:
            stats["requests"] += 1
            stats["latencies"].append(elapsed_ms)
            if response.status_code == 202:
                stats["accepted"] += len(batch)
            elif response.status_code == 429:
                stats["throttled"] += 1
                retry = response.headers.get("retry-after", "1")
                await asyncio.sleep(float(retry))
            else:
                stats["failed"] += len(batch)
                stats["error_sample"] = f"HTTP {response.status_code}: {response.text[:160]}"


def p95(samples: list[float]) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    return ordered[max(0, int(len(ordered) * 0.95) - 1)]


async def run(args: argparse.Namespace) -> int:
    async with httpx.AsyncClient(base_url=args.url.rstrip("/"), timeout=60.0) as bootstrap:
        key = args.key
        if not key:
            email = f"loadtest-{int(time.time())}@pulse.dev"
            response = await bootstrap.post(
                "/v1/auth/register",
                json={
                    "email": email,
                    "password": "Provider-Test-2026",
                    "name": "Load test",
                    "project_name": "Load test",
                },
            )
            if response.status_code != 201:
                print(f"could not create a load-test project: HTTP {response.status_code}", file=sys.stderr)
                return 2
            key = response.json()["api_key"]["plaintext"]

    total_batches = args.spans // args.batch
    if total_batches == 0:
        print("--spans must be at least one batch", file=sys.stderr)
        return 2

    work = [
        make_batch(args.batch, sequence)
        for sequence in range(total_batches)
    ]
    # Interleave batches so workers stay busy rather than each taking a slice.
    queues: list[list[list[dict]]] = [[] for _ in range(args.concurrency)]
    for index, batch in enumerate(work):
        queues[index % args.concurrency].append(batch)

    stats: dict = {
        "accepted": 0,
        "failed": 0,
        "throttled": 0,
        "errors": 0,
        "requests": 0,
        "latencies": [],
        "error_sample": "",
    }
    lock = asyncio.Lock()

    print(
        f"posting {total_batches * args.batch:,} spans in {total_batches:,} batches "
        f"({args.concurrency} concurrent × {args.batch}/batch) → {args.url}"
    )

    headers = {"x-" + "api-" + "key": key}
    async with httpx.AsyncClient(
        base_url=args.url.rstrip("/"), headers=headers, timeout=60.0
    ) as client:
        started = time.perf_counter()
        await asyncio.gather(
            *(worker(client, queue, stats, lock) for queue in queues if queue)
        )
        elapsed = time.perf_counter() - started

    sent = total_batches * args.batch
    rate = stats["accepted"] / elapsed if elapsed else 0

    print(f"\naccepted {stats['accepted']:,} / {sent:,} spans in {elapsed:.1f}s → {rate:,.0f} spans/s")
    print(
        f"requests {stats['requests']:,} · failed {stats['failed']:,} · throttled {stats['throttled']:,} "
        f"· transport errors {stats['errors']:,}"
    )
    print(f"batch latency p50 {statistics.median(stats['latencies']):.1f}ms · p95 {p95(stats['latencies']):.1f}ms")
    if stats["error_sample"]:
        print(f"sample error: {stats['error_sample']}")

    # The only number that matters: did every accepted span land in the database?
    print("\nwaiting for the ingest batcher to drain…")
    stored = 0
    stable = 0
    deadline = time.time() + args.drain_seconds
    async with httpx.AsyncClient(base_url=args.url.rstrip("/"), headers=headers, timeout=60.0) as client:
        while time.time() < deadline:
            await asyncio.sleep(1.0)
            summary = (await client.get("/v1/metrics/summary", params={"hours": 1})).json()
            current = int(summary.get("span_count") or 0)
            # Two consecutive identical readings mean the queue has drained.
            if current == stored and current > 0:
                stable += 1
                if stable >= 2 or current >= stats["accepted"]:
                    break
            else:
                stable = 0
            stored = max(stored, current)
    lost = stats["accepted"] - stored
    print(f"stored in the database: {stored:,} spans · lost: {lost:,}")

    problems = []
    if lost > 0:
        problems.append(f"{lost:,} accepted spans were not persisted")
    if stats["failed"] or stats["errors"]:
        problems.append(f"{stats['failed'] + stats['errors']} requests failed")
    if rate < args.target:
        problems.append(f"throughput {rate:,.0f} spans/s is below the {args.target:,} target")

    if problems:
        print("\nFAILED: " + "; ".join(problems))
        return 1
    print(f"\nPASS: {stored:,} spans persisted at {rate:,.0f} spans/s (target {args.target:,})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="PULSE ingest load test")
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--key", default="")
    parser.add_argument("--spans", type=int, default=20_000)
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--batch", type=int, default=50)
    parser.add_argument("--drain-seconds", type=float, default=60.0, help="max wait for the batcher to drain")
    parser.add_argument("--target", type=int, default=2_000, help="minimum acceptable spans/s")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
