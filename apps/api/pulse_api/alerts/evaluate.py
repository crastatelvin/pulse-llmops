"""Alert evaluation.

Rules are evaluated against a **window of spans**, not against individual
events, so a single slow request cannot page anyone. Each incident gets one
``alert_event`` identified by ``dedup_key`` — the same rule + the same group
values — which is what turns "row per call" (v1) into an incident with a
lifecycle: ``firing -> resolved``, with silences and a cooldown.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from ..config import Settings
from ..db import Database

log = logging.getLogger("pulse.alerts")

METRIC_SQL: dict[str, str] = {
    "p95_latency_ms": "coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms), 0)",
    "error_rate_pct": (
        "coalesce(100.0 * count(*) FILTER (WHERE status = 'error') / nullif(count(*), 0), 0)"
    ),
    "cost_usd": "coalesce(sum(cost_usd), 0)",
    "span_count": "count(*)::float8",
    "ttft_p95_ms": "coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY ttft_ms), 0)",
}

COMPARATORS = {
    "gt": lambda a, b: a > b,
    "gte": lambda a, b: a >= b,
    "lt": lambda a, b: a < b,
    "lte": lambda a, b: a <= b,
}


def _active_silence(silences: list[dict], rule_id: str) -> bool:
    now = datetime.now(tz=UTC)
    for silence in silences:
        if silence.get("rule_id") in (None, rule_id) and silence["starts_at"] <= now <= silence["ends_at"]:
            return True
    return False


async def _measure(
    db: Database, project_id: str, rule: dict[str, Any]
) -> list[dict[str, Any]]:
    metric = rule["metric"]
    expr = METRIC_SQL.get(metric)
    if expr is None:
        return []
    group_by = [
        g for g in (rule.get("group_by") or []) if g in {"model", "provider", "environment", "kind"}
    ]
    if group_by:
        group_select = "".join(f", coalesce({g}, '(none)') AS {g}" for g in group_by)
        # positions 1 and 2 are the aggregates, so the group columns start at 3
        group_positions = ", ".join(str(i + 3) for i in range(len(group_by)))
        sql = f"""
            SELECT {expr} AS value, count(*) AS samples {group_select}
            FROM spans
            WHERE project_id = %s::uuid
              AND start_time >= now() - (%s || ' seconds')::interval
            GROUP BY {group_positions}
        """
    else:
        sql = f"""
            SELECT {expr} AS value, count(*) AS samples
            FROM spans
            WHERE project_id = %s::uuid
              AND start_time >= now() - (%s || ' seconds')::interval
        """
    return await db.fetch(sql, (project_id, rule["window_s"]))


async def evaluate_project(
    db: Database, settings: Settings, project_id: str
) -> list[dict[str, Any]]:
    """Evaluate every enabled rule for a project. Returns the transitions."""
    rules = await db.fetch(
        """SELECT id::text, name, metric, comparator, threshold::float8 AS threshold, window_s,
                  group_by, min_count, cooldown_s, severity, channel_ids::text[] AS channel_ids
           FROM alert_rules WHERE project_id = %s::uuid AND enabled""",
        (project_id,),
    )
    silences = await db.fetch(
        """SELECT rule_id::text, starts_at, ends_at FROM silences
           WHERE project_id = %s::uuid AND now() BETWEEN starts_at AND ends_at""",
        (project_id,),
    )
    transitions: list[dict[str, Any]] = []

    for rule in rules:
        rows = await _measure(db, project_id, rule)
        compare = COMPARATORS[rule["comparator"]]
        breached_keys: set[str] = set()

        for row in rows:
            value = float(row.get("value") or 0)
            samples = int(row.get("samples") or 0)
            groups = {g: row.get(g) for g in (rule.get("group_by") or []) if g in row}
            group_label = ":".join(f"{k}={v}" for k, v in sorted(groups.items())) or "all"
            dedup_key = f"{rule['id']}|{group_label}"

            if samples < int(rule["min_count"] or 0) or not compare(value, float(rule["threshold"])):
                continue

            breached_keys.add(dedup_key)
            if _active_silence(silences, rule["id"]):
                continue

            existing = await db.fetchone(
                """SELECT id, state, first_seen FROM alert_events
                   WHERE rule_id = %s::uuid AND dedup_key = %s AND state = 'firing'
                   ORDER BY id DESC LIMIT 1""",
                (rule["id"], dedup_key),
            )
            meta = json.dumps({"groups": groups, "samples": samples})
            if existing:
                await db.execute(
                    """UPDATE alert_events SET value = %s, last_seen = now(), meta = %s
                       WHERE id = %s""",
                    (value, meta, existing["id"]),
                )
            else:
                recent = await db.fetchone(
                    """SELECT id FROM alert_events
                       WHERE rule_id = %s::uuid AND dedup_key = %s
                         AND last_seen > now() - (%s || ' seconds')::interval
                       ORDER BY id DESC LIMIT 1""",
                    (rule["id"], dedup_key, rule["cooldown_s"]),
                )
                if recent:
                    continue
                event = await db.fetchone(
                    """INSERT INTO alert_events (rule_id, project_id, dedup_key, state, value,
                                                 threshold, meta)
                       VALUES (%s::uuid, %s::uuid, %s, 'firing', %s, %s, %s::jsonb)
                       RETURNING id""",
                    (rule["id"], project_id, dedup_key, value, rule["threshold"], meta),
                )
                transitions.append(
                    {
                        "event_id": (event or {}).get("id"),
                        "rule_id": rule["id"],
                        "rule": rule["name"],
                        "state": "firing",
                        "value": value,
                        "threshold": rule["threshold"],
                        "metric": rule["metric"],
                        "severity": rule["severity"],
                        "group": group_label,
                        "channel_ids": rule["channel_ids"] or [],
                    }
                )

        # Resolve incidents that are no longer breaching.
        open_events = await db.fetch(
            """SELECT id, dedup_key FROM alert_events
               WHERE rule_id = %s::uuid AND state = 'firing'""",
            (rule["id"],),
        )
        for event in open_events:
            if event["dedup_key"] in breached_keys:
                continue
            await db.execute(
                "UPDATE alert_events SET state = 'resolved', resolved_at = now() WHERE id = %s",
                (event["id"],),
            )
            transitions.append(
                {
                    "event_id": event["id"],
                    "rule_id": rule["id"],
                    "rule": rule["name"],
                    "state": "resolved",
                    "severity": rule["severity"],
                    "channel_ids": rule["channel_ids"] or [],
                }
            )
    return transitions
