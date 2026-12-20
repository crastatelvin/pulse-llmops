"""Rollups: additive metrics are exact, percentiles are a stated approximation."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from pulse_api.config import Settings
from pulse_api.db import Database
from pulse_api.repo import metrics as metrics_repo
from pulse_api.repo.metrics import MetricWindow
from pulse_api.rollups import (
    breakdown_from_rollups,
    refresh,
    summary_from_rollups,
    timeseries_from_rollups,
)

TEST_URL = os.environ["PULSE_DATABASE_URL"]


@pytest.fixture()
async def database():
    db = Database(Settings(database_url=TEST_URL))
    await db.open()
    yield db
    await db.close()


async def new_project(database: Database) -> str:
    row = await database.fetchone(
        "INSERT INTO projects (name, slug) VALUES ('rollups', %s) RETURNING id::text",
        (f"rollups-{uuid.uuid4().hex[:8]}",),
    )
    return row["id"]


async def seed(database: Database, project_id: str, *, start: datetime, count: int, model: str, latency_base: int) -> None:
    for index in range(count):
        await database.execute(
            """INSERT INTO spans (project_id, trace_id, span_id, name, kind, status, start_time,
                                  latency_ms, provider, model, input_tokens, output_tokens, cost_usd,
                                  environment, ttft_ms)
               VALUES (%s::uuid, gen_random_uuid(), %s, 'gen_ai.client.inference', 'llm', %s,
                       %s, %s, 'groq', %s, 10, 5, 0.0002, 'production', 40)""",
            (
                project_id,
                uuid.uuid4().hex[:16],
                "error" if index % 10 == 0 else "ok",
                start + timedelta(seconds=index),
                latency_base + index,
                model,
            ),
        )


async def test_additive_metrics_are_exact_against_raw_spans(database):
    project = await new_project(database)
    start = datetime.now(tz=UTC) - timedelta(minutes=20)
    await seed(database, project, start=start, count=40, model="llama-3.1-8b-instant", latency_base=100)

    window = MetricWindow(project_id=project, start=start - timedelta(minutes=1), end=start + timedelta(minutes=5))
    raw = await metrics_repo.summary(database, project, window)
    await refresh(database, window.start, window.end + timedelta(minutes=1))
    rolled = await summary_from_rollups(database, project, window.start, window.end + timedelta(minutes=1))

    assert rolled["span_count"] == raw["span_count"] == 40
    assert rolled["error_count"] == raw["error_count"] == 4
    assert int(rolled["input_tokens"]) == int(raw["input_tokens"]) == 400
    assert round(float(rolled["cost_usd"]), 8) == round(float(raw["cost_usd"]), 8)
    assert rolled["approximate_percentiles"] is True


async def test_percentiles_are_close_and_flagged(database):
    project = await new_project(database)
    start = datetime.now(tz=UTC) - timedelta(minutes=30)
    await seed(database, project, start=start, count=60, model="mock-small", latency_base=200)

    window = MetricWindow(project_id=project, start=start - timedelta(minutes=1), end=start + timedelta(minutes=10))
    raw = await metrics_repo.summary(database, project, window)
    await refresh(database, window.start, window.end + timedelta(minutes=1))
    rolled = await summary_from_rollups(database, project, window.start, window.end + timedelta(minutes=1))

    # Weighted minute percentiles are an approximation; it must stay within 10%.
    for key in ("p50_ms", "p95_ms"):
        raw_value = float(raw[key]) or 1.0
        delta = abs(float(rolled[key]) - raw_value) / raw_value
        assert delta < 0.10, f"{key}: rollup {rolled[key]} vs raw {raw_value} ({delta:.1%} off)"


async def test_refresh_is_idempotent(database):
    project = await new_project(database)
    start = datetime.now(tz=UTC) - timedelta(minutes=5)
    await seed(database, project, start=start, count=12, model="mock-small", latency_base=90)

    first = await refresh(database, start - timedelta(minutes=1), start + timedelta(minutes=2))
    second = await refresh(database, start - timedelta(minutes=1), start + timedelta(minutes=2))

    assert first.rows >= 1
    assert second.rows == first.rows, "re-running must not duplicate buckets"


async def test_timeseries_from_rollups_is_gap_filled(database):
    project = await new_project(database)
    start = datetime.now(tz=UTC) - timedelta(hours=6)
    await seed(database, project, start=start, count=20, model="mock-small", latency_base=150)
    await refresh(database, start - timedelta(minutes=1), start + timedelta(minutes=5))

    points = await timeseries_from_rollups(
        database, project, start - timedelta(hours=1), datetime.now(tz=UTC), "hour", 3600
    )
    assert len(points) >= 2
    assert all("p95_ms" in point for point in points)
    assert any(point["span_count"] > 0 for point in points)


async def test_breakdown_from_rollups_groups_by_model(database):
    project = await new_project(database)
    start = datetime.now(tz=UTC) - timedelta(minutes=15)
    await seed(database, project, start=start, count=6, model="model-a", latency_base=100)
    await seed(database, project, start=start, count=3, model="model-b", latency_base=100)
    await refresh(database, start - timedelta(minutes=1), start + timedelta(minutes=5))

    rows = await breakdown_from_rollups(
        database, project, start - timedelta(minutes=1), start + timedelta(minutes=5), "model"
    )
    counts = {row["key"]: row["span_count"] for row in rows}
    assert counts.get("model-a") == 6
    assert counts.get("model-b") == 3


def test_rollup_threshold_switches_by_window_length():
    now = datetime.now(tz=UTC)
    short = MetricWindow(project_id="p", start=now - timedelta(hours=6), end=now)
    long = MetricWindow(project_id="p", start=now - timedelta(days=7), end=now)
    assert metrics_repo.should_use_rollups(short, 24) is False
    assert metrics_repo.should_use_rollups(long, 24) is True
