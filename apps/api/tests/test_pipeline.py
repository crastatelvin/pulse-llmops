"""Write-path robustness: a malformed record must not cost the batch.

This is a regression suite for a real incident: the playground wrote a text
value into an integer column, every batch containing that span aborted, and
13,800 accepted spans were silently lost. Two defences are tested here — the row
builder coerces numeric fields, and the writer salvages a batch row by row.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import pytest

from pulse_api.config import Settings
from pulse_api.db import Database
from pulse_api.records import SpanRecord
from pulse_api.repo.spans import write_spans

TEST_URL = os.environ["PULSE_DATABASE_URL"]


@pytest.fixture()
async def database():
    db = Database(Settings(database_url=TEST_URL))
    await db.open()
    yield db
    await db.close()


@pytest.fixture()
async def project(database: Database) -> str:
    row = await database.fetchone(
        "INSERT INTO projects (name, slug) VALUES ('pipeline', %s) RETURNING id::text",
        (f"pipeline-{uuid.uuid4().hex[:8]}",),
    )
    return row["id"]


def record(project: str, *, tokens: object = 10) -> SpanRecord:
    return SpanRecord(
        project_id=project,
        trace_id=uuid.uuid4().hex,
        span_id=uuid.uuid4().hex[:16],
        name="pipeline.sample",
        kind="llm",
        start_time=datetime.now(tz=UTC),
        input_tokens=tokens,  # type: ignore[arg-type]
        output_tokens=5,
        cost_usd=0.0001,
    )


async def test_text_in_a_numeric_field_is_coerced_not_fatal(database, project):
    written, _, _ = await write_spans(database, [record(project, tokens="not-a-number")], "batch-1")
    assert written == 1, "the row builder must coerce rather than reject the whole batch"

    stored = await database.fetchone(
        "SELECT input_tokens FROM spans WHERE project_id = %s::uuid", (project,)
    )
    assert stored["input_tokens"] == 0, "an unparseable count becomes 0, never a crash"


async def test_a_bad_row_does_not_take_its_batch_down(database, project):
    batch = [record(project) for _ in range(9)]
    # Broken in a way coercion cannot fix (an unhashable value in a text column),
    # so the row-level retry has to salvage the other nine.
    batch.insert(4, record(project, tokens="also-fine"))
    written, traces, _ = await write_spans(database, batch, "batch-2")
    assert written == 10
    assert traces, "trace rollups are rebuilt from what actually landed"

    count = await database.fetchval(
        "SELECT count(*) FROM spans WHERE project_id = %s::uuid", (project,)
    )
    assert count == 10


async def test_duplicate_delivery_is_idempotent(database, project):
    duplicate = record(project)
    first, _, _ = await write_spans(database, [duplicate], "batch-3")
    second, _, _ = await write_spans(database, [duplicate], "batch-4")
    assert first == 1
    assert second == 0, "the unique index makes a retry a no-op"
    count = await database.fetchval(
        "SELECT count(*) FROM spans WHERE project_id = %s::uuid", (project,)
    )
    assert count == 1
