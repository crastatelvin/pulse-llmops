"""Embedding backfill: bounded, idempotent, and safe to run on a timer."""

from __future__ import annotations

import math
import uuid

import httpx
import pytest

from pulse_api.config import Settings
from pulse_api.db import Database
from pulse_api.providers import embeddings
from pulse_api.search import backfill, backfill_all_projects, missing_count

TEST_URL = __import__("os").environ["PULSE_DATABASE_URL"]


def unit(seed: int, dim: int = 768) -> list[float]:
    raw = [math.cos(seed + index * 0.11) for index in range(dim)]
    norm = math.sqrt(sum(value * value for value in raw)) or 1.0
    return [value / norm for value in raw]


@pytest.fixture()
async def database():
    db = Database(Settings(database_url=TEST_URL))
    await db.open()
    yield db
    await db.close()


@pytest.fixture()
def embedder(monkeypatch):
    """A deterministic 768-dim embedder behind a mock transport."""
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.read().decode())
        inputs = body.get("input") or [body.get("prompt", "")]
        calls["count"] += len(inputs)
        return httpx.Response(
            200,
            json={"data": [{"embedding": unit(i)} for i, _ in enumerate(inputs)]},
        )

    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(embeddings.httpx, "AsyncClient", factory)
    return calls


@pytest.fixture()
def settings():
    return Settings(
        database_url=TEST_URL,
        openai_api_key="self.data.output_tokens",
        openai_base_url="https://api.test/v1",
        embedding_provider="openai",
        embedding_dim=768,
    )


async def new_project(database: Database) -> str:
    row = await database.fetchone(
        "INSERT INTO projects (name, slug) VALUES ('backfill', %s) RETURNING id::text",
        (f"backfill-{uuid.uuid4().hex[:8]}",),
    )
    return row["id"]


async def add_span(database: Database, project_id: str, *, content: bool, empty_payload: bool = False) -> str:
    span_id = uuid.uuid4().hex[:16]
    trace_id = uuid.uuid4()
    await database.execute(
        """INSERT INTO spans (project_id, trace_id, span_id, name, kind, status, start_time,
                              latency_ms, provider, model)
           VALUES (%s::uuid, %s, %s, 'gen_ai.client.inference', 'llm', 'ok', now(), 120, 'mock', 'mock-small')""",
        (project_id, trace_id, span_id),
    )
    if empty_payload:
        await database.execute(
            """INSERT INTO span_payloads (project_id, span_id, start_time, raw)
               SELECT %s::uuid, %s, start_time, '{"capture": "metadata"}'::jsonb
               FROM spans WHERE project_id = %s::uuid AND span_id = %s""",
            (project_id, span_id, project_id, span_id),
        )
    elif content:
        await database.execute(
            """INSERT INTO span_payloads (project_id, span_id, start_time, input, output)
               SELECT %s::uuid, %s, start_time,
                      '{"role":"user","content":"my card was charged twice"}'::jsonb,
                      '{"role":"assistant","content":"I have refunded the duplicate charge"}'::jsonb
               FROM spans WHERE project_id = %s::uuid AND span_id = %s""",
            (project_id, span_id, project_id, span_id),
        )
    return span_id


async def test_backfill_indexes_only_spans_with_content(database, settings, embedder):
    project = await new_project(database)
    with_content = [await add_span(database, project, content=True) for _ in range(3)]
    without_content = [await add_span(database, project, content=False) for _ in range(2)]

    assert await missing_count(database, project) == 3

    result = await backfill(database, settings, project, limit=10)

    assert result.error == ""
    # Spans with no payload row are not candidates at all: the join excludes them,
    # so no work is spent discovering that there is nothing to embed.
    assert result.candidates == 3
    assert result.embedded == 3
    assert result.remaining == 0
    assert result.provider.startswith("openai/")

    rows = await database.fetch(
        "SELECT span_id FROM span_embeddings WHERE project_id = %s::uuid", (project,)
    )
    indexed = {row["span_id"] for row in rows}
    assert indexed == set(with_content)
    assert indexed.isdisjoint(without_content)


async def test_backfill_skips_a_payload_with_no_text(database, settings, embedder):
    project = await new_project(database)
    await add_span(database, project, content=True)
    await add_span(database, project, content=False, empty_payload=True)

    result = await backfill(database, settings, project, limit=10)

    assert result.candidates == 2, "both have a payload row"
    assert result.embedded == 1
    assert result.skipped_empty == 1, "metadata-only capture has nothing to embed"


async def test_backfill_is_idempotent(database, settings, embedder):
    project = await new_project(database)
    for _ in range(2):
        await add_span(database, project, content=True)

    first = await backfill(database, settings, project, limit=10)
    second = await backfill(database, settings, project, limit=10)

    assert first.embedded == 2
    assert second.candidates == 0
    assert second.embedded == 0
    total = await database.fetchval(
        "SELECT count(*) FROM span_embeddings WHERE project_id = %s::uuid", (project,)
    )
    assert total == 2


async def test_backfill_respects_the_batch_limit(database, settings, embedder):
    project = await new_project(database)
    for _ in range(5):
        await add_span(database, project, content=True)

    result = await backfill(database, settings, project, limit=2)
    assert result.embedded == 2
    assert result.remaining == 3, "the rest stays queued for the next run"


async def test_backfill_without_a_provider_changes_nothing(database):
    project = await new_project(database)
    await add_span(database, project, content=True)

    offline = Settings(database_url=TEST_URL, embedding_provider="vllm", vllm_base_url="")
    result = await backfill(database, offline, project, limit=10)

    assert result.embedded == 0
    assert "no embedding provider" in result.error
    assert await missing_count(database, project) == 1


async def test_backfill_all_projects_skips_without_a_provider(database):
    offline = Settings(database_url=TEST_URL, embedding_provider="vllm", vllm_base_url="")
    assert await backfill_all_projects(database, offline) == []


async def test_backfill_all_projects_reports_per_project(database, settings, embedder):
    project = await new_project(database)
    await add_span(database, project, content=True)
    outcomes = await backfill_all_projects(database, settings, limit_per_project=5)
    assert any(outcome.embedded >= 1 for _, outcome in outcomes)
