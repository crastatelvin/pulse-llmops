"""Runs evaluators over spans and stores scores (+ the judge's own span)."""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from ..config import Settings
from ..cost.prices import compute_cost
from ..db import Database
from ..ingest.pipeline import SpanRecord
from ..providers import NoProviderConfigured, get_judge_provider
from ..repo.spans import write_spans
from .checkers import run_checker
from .judge import judge
from .sampling import should_sample

log = logging.getLogger("pulse.evals")

SPAN_QUERY = """
SELECT s.span_id, s.trace_id::text AS trace_id, s.name, s.model, s.provider,
       s.latency_ms, s.cost_usd::float8 AS cost_usd, s.start_time, s.status,
       p.input, p.output
FROM spans s LEFT JOIN span_payloads p
  ON p.project_id = s.project_id AND p.span_id = s.span_id AND p.start_time = s.start_time
WHERE s.project_id = %s AND s.start_time >= %s AND s.start_time < %s
  AND (%s::text IS NULL OR s.model = %s)
  AND s.kind IN ('llm','agent','tool')
ORDER BY s.start_time DESC
LIMIT %s
"""


def _context(row: dict[str, Any]) -> dict[str, Any]:
    payload_in = row.get("input")
    payload_out = row.get("output")
    return {
        "input": payload_in,
        "output": payload_out,
        "latency_ms": row.get("latency_ms"),
        "cost_usd": row.get("cost_usd"),
        "status": row.get("status"),
        "model": row.get("model"),
        "name": row.get("name"),
        "span_id": row.get("span_id"),
    }


async def _store_score(
    db: Database,
    project_id: str,
    span_id: str,
    trace_id: str | None,
    evaluator_id: str,
    value: float,
    label: str,
    explanation: str,
    source: str = "judge",
    judge_span_id: str | None = None,
) -> None:
    await db.execute(
        """INSERT INTO scores (project_id, span_id, trace_id, evaluator_id, value, label,
                               explanation, source, judge_span_id)
           VALUES (%s::uuid, %s, %s::uuid, %s::uuid, %s, %s, %s, %s, %s)""",
        (
            project_id,
            span_id,
            trace_id,
            evaluator_id,
            value,
            label,
            explanation,
            source,
            judge_span_id,
        ),
    )


async def _store_judge_span(
    db: Database,
    project_id: str,
    settings: Settings,
    evaluator_name: str,
    response: Any,
    parent_trace_id: str,
) -> str:
    """Record the judge's own LLM call so its cost is visible, not hidden."""
    cost, _known = compute_cost(
        response.provider, response.model, response.input_tokens, response.output_tokens
    )
    start = datetime.now(tz=UTC)
    in_tok = response.input_tokens
    span_id = hashlib.sha256(f"{evaluator_name}:{uuid.uuid4()}".encode()).hexdigest()[:16]
    record = SpanRecord(
        project_id=project_id,
        trace_id=parent_trace_id,
        span_id=span_id,
        name=f"judge.{evaluator_name}",
        kind="llm",
        status="ok",
        start_time=start,
        end_time=start,
        latency_ms=int(response.latency_ms),
        provider=response.provider,
        model=response.model,
        operation="judge",
        input_tokens=in_tok,
        output_tokens=response.output_tokens,        cost_usd=float(cost),
        attributes={
            "gen_ai.provider.name": response.provider,
            "gen_ai.request.model": response.model,
            "pulse.judge": "true",
            "pulse.judge.model": response.model,
        },
    )
    await write_spans(db, [record], uuid.uuid4().hex)
    return span_id


async def run_evaluator(
    db: Database,
    settings: Settings,
    project_id: str,
    evaluator: dict[str, Any],
    limit: int = 50,
    hours: int = 24,
) -> dict[str, Any]:
    """Evaluate recent spans with one evaluator. Returns a small report."""
    from datetime import timedelta

    end = datetime.now(tz=UTC)
    start = end - timedelta(hours=hours)
    config = evaluator.get("config") or {}
    model_filter = config.get("model") if isinstance(config, dict) else None
    rows = await db.fetch(
        SPAN_QUERY,
        (project_id, start, end, model_filter, model_filter, min(limit * 4, 400)),
    )

    # Deterministic checkers are pure functions: they must work with no provider
    # at all. Only a judge needs a model, and a judge without one reports that
    # rather than quietly scoring nothing.
    provider = None
    provider_error = ""
    if evaluator["kind"] == "llm_judge":
        try:
            provider = await get_judge_provider(settings)
        except NoProviderConfigured as exc:
            return {
                "evaluator": evaluator["name"],
                "kind": evaluator["kind"],
                "judged": 0,
                "skipped_by_sampling": 0,
                "failed": 0,
                "provider": "none",
                "provider_error": str(exc),
                "window_hours": hours,
            }
    judged = 0
    skipped = 0
    failed = 0
    provider_name = ""
    for row in rows:
        if judged >= limit:
            break
        if not should_sample(evaluator["id"], row["span_id"], int(evaluator["sampling_bp"] or 0)):
            skipped += 1
            continue
        ctx = _context(row)
        try:
            if evaluator["kind"] == "deterministic":
                result = run_checker(config, ctx)
                await _store_score(
                    db,
                    project_id,
                    row["span_id"],
                    row["trace_id"],
                    evaluator["id"],
                    result["value"],
                    result["label"],
                    result["explanation"],
                    source="judge",
                )
            else:
                rubric = str(config.get("rubric") or "Judge whether the response is correct and useful.")
                verdict, response = await judge(
                    provider,
                    settings.judge_model or config.get("judge_model") or "mock-judge",
                    rubric,
                    ctx["input"],
                    ctx["output"],
                )
                provider_name = response.provider
                judge_span = await _store_judge_span(
                    db, project_id, settings, evaluator["name"], response, row["trace_id"]
                )
                await _store_score(
                    db,
                    project_id,
                    row["span_id"],
                    row["trace_id"],
                    evaluator["id"],
                    verdict["value"],
                    verdict["label"],
                    verdict["explanation"],
                    source="judge",
                    judge_span_id=judge_span,
                )
            judged += 1
        except Exception:
            failed += 1
            log.warning("evaluator %s failed on span %s", evaluator["name"], row["span_id"], exc_info=True)

    return {
        "evaluator": evaluator["name"],
        "kind": evaluator["kind"],
        "judged": judged,
        "skipped_by_sampling": skipped,
        "failed": failed,
        "provider": provider_name or (provider.name if provider else "none"),
        "provider_error": provider_error,
        "window_hours": hours,
    }


async def run_all_scheduled(db: Database, settings: Settings, project_id: str) -> list[dict]:
    rows = await db.fetch(
        """SELECT id::text, name, kind, config, sampling_bp
           FROM evaluators WHERE project_id = %s::uuid AND enabled
             AND kind IN ('deterministic','llm_judge')""",
        (project_id,),
    )
    reports = []
    for evaluator in rows:
        if int(evaluator.get("sampling_bp") or 0) <= 0:
            continue
        reports.append(await run_evaluator(db, settings, project_id, evaluator, limit=25, hours=1))
    return reports
