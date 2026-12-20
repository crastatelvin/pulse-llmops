"""Embedding backfill: index a project's history so semantic search has something to search.

Designed to be safe to run repeatedly and cheap to run often:

* only spans that have captured content are candidates (a span with the capture
  policy set to ``none`` has nothing to embed),
* spans already indexed are skipped, so a run after a failure resumes cleanly,
* the batch size is bounded, so this can run on a timer without monopolising a
  provider or the database,
* if no embedding provider is reachable the run reports that and changes nothing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from .config import Settings
from .db import Database
from .providers.embeddings import NotConfigured, embed_many, resolve, span_text

log = logging.getLogger("pulse.search")

CANDIDATE_SQL = """
SELECT s.span_id, s.name, p.input, p.output
FROM spans s
JOIN span_payloads p
  ON p.project_id = s.project_id AND p.span_id = s.span_id AND p.start_time = s.start_time
LEFT JOIN span_embeddings e
  ON e.project_id = s.project_id AND e.span_id = s.span_id
WHERE s.project_id = %s::uuid
  AND e.span_id IS NULL
  AND s.kind IN ('llm', 'agent', 'tool', 'retrieval')
ORDER BY s.start_time DESC
LIMIT %s
"""

MISSING_SQL = """
SELECT count(*) AS missing
FROM spans s
JOIN span_payloads p
  ON p.project_id = s.project_id AND p.span_id = s.span_id AND p.start_time = s.start_time
LEFT JOIN span_embeddings e
  ON e.project_id = s.project_id AND e.span_id = s.span_id
WHERE s.project_id = %s::uuid
  AND e.span_id IS NULL
  AND s.kind IN ('llm', 'agent', 'tool', 'retrieval')
"""


@dataclass
class BackfillResult:
    candidates: int = 0
    embedded: int = 0
    skipped_empty: int = 0
    remaining: int = 0
    provider: str = ""
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidates": self.candidates,
            "embedded": self.embedded,
            "skipped_empty": self.skipped_empty,
            "remaining": self.remaining,
            "provider": self.provider,
            "error": self.error,
        }


async def missing_count(db: Database, project_id: str) -> int:
    value = await db.fetchval(MISSING_SQL, (project_id,))
    return int(value or 0)


async def backfill(
    db: Database, settings: Settings, project_id: str, limit: int = 100
) -> BackfillResult:
    """Embed up to ``limit`` un-indexed spans for one project."""
    result = BackfillResult()

    embedder = resolve(settings)
    if embedder is None:
        result.error = "no embedding provider configured"
        return result
    result.provider = f"{embedder.provider_id}/{embedder.model}"

    rows = await db.fetch(CANDIDATE_SQL, (project_id, max(1, min(limit, 500))))
    result.candidates = len(rows)
    if not rows:
        result.remaining = await missing_count(db, project_id)
        return result

    texts: list[str] = []
    kept: list[str] = []
    for row in rows:
        text = span_text({"input": row.get("input"), "output": row.get("output")}, row["name"])
        if len(text.strip()) <= len(str(row["name"])):  # name only: nothing to embed
            result.skipped_empty += 1
            continue
        texts.append(text)
        kept.append(row["span_id"])

    if not texts:
        result.remaining = await missing_count(db, project_id)
        return result

    try:
        vectors = await embed_many(settings, texts)
    except NotConfigured as exc:
        result.error = str(exc)[:300]
        return result
    except Exception as exc:
        result.error = f"{type(exc).__name__}: {exc}"[:300]
        log.warning("backfill embedding failed for project %s: %s", project_id, result.error)
        return result

    if len(vectors) != len(kept):
        result.error = f"provider returned {len(vectors)} vectors for {len(kept)} spans"
        return result

    inserted = 0
    for span_id, vector in zip(kept, vectors, strict=True):
        literal = "[" + ",".join(f"{value:.6f}" for value in vector) + "]"
        try:
            await db.execute(
                """INSERT INTO span_embeddings (project_id, span_id, model, embedding)
                   VALUES (%s::uuid, %s, %s, %s::vector)
                   ON CONFLICT (project_id, span_id) DO NOTHING""",
                (project_id, span_id, result.provider, literal),
            )
            inserted += 1
        except Exception as exc:  # one bad row must not abort the batch
            log.warning("could not store embedding for %s: %s", span_id, exc)

    result.embedded = inserted
    result.remaining = await missing_count(db, project_id)
    log.info(
        "backfill project=%s embedded=%s skipped=%s remaining=%s provider=%s",
        project_id,
        result.embedded,
        result.skipped_empty,
        result.remaining,
        result.provider,
    )
    return result


async def backfill_all_projects(
    db: Database, settings: Settings, limit_per_project: int = 100
) -> list[tuple[str, BackfillResult]]:
    if resolve(settings) is None:
        return []
    projects = await db.fetch("SELECT id::text FROM projects")
    out: list[tuple[str, BackfillResult]] = []
    for project in projects:
        outcome = await backfill(db, settings, project["id"], limit=limit_per_project)
        if outcome.embedded or outcome.error:
            out.append((project["id"], outcome))
    return out
