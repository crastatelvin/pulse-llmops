"""Retention: export a cold partition, verify it, then drop it — in that order."""

from __future__ import annotations

import gzip
import os
from datetime import UTC, date, datetime, timedelta

import pytest

from pulse_api.config import Settings
from pulse_api.db import Database
from pulse_api.retention import (
    cold_partitions,
    export_partition,
    list_partitions,
    partition_day,
)

TEST_URL = os.environ["PULSE_DATABASE_URL"]


@pytest.fixture()
async def database():
    db = Database(Settings(database_url=TEST_URL))
    await db.open()
    yield db
    await db.close()


def make_partition_sql(name: str, day: date) -> str:
    low = f"{day.isoformat()} 00:00:00+00"
    high = f"{(day + timedelta(days=1)).isoformat()} 00:00:00+00"
    return (
        f"CREATE TABLE IF NOT EXISTS {name} PARTITION OF spans "
        f"FOR VALUES FROM ('{low}') TO ('{high}')"
    )


async def seed_partition(database: Database, project_id: str, day: date, rows: int) -> str:
    name = f"spans_{day.strftime('%Y%m%d')}"
    # Tests must be re-runnable: a partition left behind by a failed run would
    # otherwise inflate the row count and make the assertion meaningless.
    await database.execute(f"DROP TABLE IF EXISTS {name}")
    await database.execute(make_partition_sql(name, day))
    stamp = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
    for index in range(rows):
        await database.execute(
            """INSERT INTO spans (project_id, trace_id, span_id, name, kind, status,
                                  start_time, input_tokens, output_tokens, cost_usd,
                                  attributes, environment)
               VALUES (%s::uuid, gen_random_uuid(), %s, %s, 'llm', 'ok', %s, 10, 5, 0.0001,
                       '{"retention": "test"}'::jsonb, 'test')""",
            (project_id, f"r{index:04d}{day.strftime('%m%d')}", f"span.{index}", stamp),
        )
    return name


def test_partition_day_parsing():
    assert partition_day("spans_20260101") == date(2026, 1, 1)
    assert partition_day("spans_default") is None
    assert partition_day("unrelated") is None


def test_cold_partitions_respects_the_window():
    today = date(2026, 3, 31)
    partitions = [
        type("P", (), {"name": "a", "day": date(2026, 3, 30), "rows": 1, "size_bytes": 1})(),
        type("P", (), {"name": "b", "day": date(2026, 1, 1), "rows": 1, "size_bytes": 1})(),
        type("P", (), {"name": "c", "day": date(2026, 2, 1), "rows": 1, "size_bytes": 1})(),
    ]
    cold = cold_partitions(partitions, retention_days=30, today=today)
    assert [p.name for p in cold] == ["b", "c"], "oldest first, warm partitions excluded"


async def test_export_writes_a_verified_file_then_drops(database, tmp_path):
    project = await database.fetchone(
        "SELECT id::text FROM projects ORDER BY created_at LIMIT 1"
    )
    if project is None:  # pragma: no cover - the suite seeds projects
        pytest.skip("no project rows available")

    day = date(2026, 1, 15)
    name = await seed_partition(database, project["id"], day, rows=3)

    before = await database.fetchval(f"SELECT count(*) FROM {name}")
    assert before == 3

    settings = Settings(database_url=TEST_URL, export_dir=str(tmp_path))
    result = await export_partition(database, settings, name, drop_after=True)

    assert result.error == "", result.error
    assert result.rows == 3
    assert result.writer.startswith("parquet") or result.writer.startswith("csv")
    assert result.dropped is True

    files = list(tmp_path.iterdir())
    assert len(files) == 1
    if result.writer.startswith("parquet"):
        import pyarrow.parquet as pq

        assert pq.ParquetFile(files[0]).metadata.num_rows == 3
    else:
        with gzip.open(files[0], "rt", encoding="utf-8") as handle:
            assert sum(1 for _ in handle) - 1 == 3

    exists = await database.fetchval(
        "SELECT to_regclass(%s) IS NOT NULL", (name,)
    )
    assert exists is False, "the partition must be gone"


async def test_failed_export_keeps_the_partition(database, tmp_path):
    project = await database.fetchone("SELECT id::text FROM projects ORDER BY created_at LIMIT 1")
    if project is None:  # pragma: no cover
        pytest.skip("no project rows available")

    day = date(2026, 1, 16)
    name = await seed_partition(database, project["id"], day, rows=2)

    # A file that already exists simulates a partial previous attempt.
    (tmp_path / f"{name}.parquet").write_bytes(b"not parquet")

    settings = Settings(database_url=TEST_URL, export_dir=str(tmp_path))
    result = await export_partition(database, settings, name, drop_after=True)

    assert result.error, "an existing export must abort the drop"
    still_there = await database.fetchval("SELECT to_regclass(%s) IS NOT NULL", (name,))
    assert still_there is True, "never delete data we have not verified"

    await database.execute(f"DROP TABLE IF EXISTS {name}")


async def test_list_partitions_counts_rows(database):
    partitions = await list_partitions(database)
    assert isinstance(partitions, list)
    for partition in partitions:
        assert partition.rows >= 0
        assert partition.name.startswith("spans_")
