"""Durable fixed-window rate limiting backed by Postgres.

Correct across workers and restarts, unlike an in-process counter.
"""

from __future__ import annotations

import math
import time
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
