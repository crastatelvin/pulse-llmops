"""Durable fixed-window rate limiting backed by Postgres.

Correct across workers and restarts, unlike an in-process counter.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from ..db import Database


@dataclass
class RateVerdict:
    allowed: bool
    remaining: int
    retry_after: int


class RateLimiter:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def check(self, key: str, limit: int, window_s: int = 60) -> RateVerdict:
        if limit <= 0:
            return RateVerdict(True, limit, 0)
        now = int(time.time())
        bucket_start = now - (now % window_s)
        bucket = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(bucket_start)) + "Z"
        row = await self._db.fetchone(
            """INSERT INTO rate_counters (bucket, key, count) VALUES (%s::timestamptz, %s, 1)
               ON CONFLICT (bucket, key) DO UPDATE SET count = rate_counters.count + 1
               RETURNING count""",
            (bucket, key),
        )
        used = int((row or {}).get("count", 1))
        remaining = max(0, limit - used)
        retry_after = max(1, math.ceil(window_s - (now - bucket_start)))
        return RateVerdict(used <= limit, remaining, retry_after if used > limit else 0)


class InProcessLimiter:
    """Sliding-window limiter that never touches the database.

    Used on the ingest path, where a durable counter per request cost more than
    it protected: 32 concurrent producers saturated the 10-connection pool and
    throughput fell from ~2,100 to ~390 spans/s. Global ingest backpressure is
    the bounded pipeline queue (which returns 429 + Retry-After); this limiter
    exists to stop one credential monopolising a worker.
    """

    def __init__(self, limit: int, window_seconds: int = 60) -> None:
        self.limit = limit
        self.window = window_seconds
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def check(self, key: str, limit: int | None = None, window_s: int | None = None) -> RateVerdict:
        limit = self.limit if limit is None else limit
        window = self.window if window_s is None else window_s
        if limit <= 0:
            return RateVerdict(True, limit, 0)
        now = time.time()
        async with self._lock:
            bucket = self._events[key]
            while bucket and bucket[0] < now - window:
                bucket.popleft()
            if len(bucket) >= limit:
                retry = max(1, int(bucket[0] + window - now) + 1)
                return RateVerdict(False, 0, retry)
            bucket.append(now)
            return RateVerdict(True, limit - len(bucket), 0)
