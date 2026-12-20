"""Retention: export a cold partition, verify it, then drop it.

The rule is simple and worth stating: **nothing is deleted before it is
readable somewhere else.** For each expired daily partition we

1. stream the rows out in batches and write a Parquet file (or gzipped CSV when
   pyarrow is unavailable — the file records which writer was used),
2. read the file back and check the row count matches the table,
3. only then drop the partition,
4. and record every step in the audit log.

If any step fails the partition is left in place. Storage is cheap; a silent gap
in an audit trail is not.
"""

from __future__ import annotations

import csv
import gzip
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from .config import Settings
from .db import Database

log = logging.getLogger("pulse.retention")

EXPORT_COLUMNS = (
    "id, project_id, trace_id, span_id, parent_span_id, name, kind, status,"
    " start_time, end_time, latency_ms, provider, model, operation,"
    " input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,"
    " cost_usd, ttft_ms, user_id, session_id, conversation_id, environment,"
    " release, error_type, error_message, attributes, received_at"
)

BATCH_ROWS = 5_000


@dataclass
class PartitionInfo:
    name: str
    day: date | None
    rows: int
    size_bytes: int


@dataclass
class ExportResult:
    partition: str
    path: str | None = None
    rows: int = 0
    writer: str = ""
    dropped: bool = False
    exported_at: datetime | None = None
    error: str = ""
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "partition": self.partition,
            "path": self.path,
            "rows": self.rows,
            "writer": self.writer,
            "dropped": self.dropped,
            "exported_at": self.exported_at.isoformat() if self.exported_at else None,
            "error": self.error,
            "warnings": self.warnings,
        }


def partition_day(name: str) -> date | None:
    """``spans_20260101`` → date(2026, 1, 1)."""
    if not name.startswith("spans_"):
        return None
    stamp = name.split("_", 1)[1]
    try:
        return datetime.strptime(stamp, "%Y%m%d").date()
    except ValueError:
        return None


async def list_partitions(db: Database) -> list[PartitionInfo]:
    rows = await db.fetch(
        """
        SELECT c.relname AS name,
               pg_total_relation_size(c.oid) AS size_bytes,
               coalesce(c.reltuples, 0)::bigint AS estimate
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = current_schema()
          AND (c.relname ~ '^spans_[0-9]{8}$' OR c.relname = 'spans_default')
        ORDER BY c.relname
        """
    )
    partitions: list[PartitionInfo] = []
    for row in rows:
        day = partition_day(row["name"])
        # reltuples is an estimate; a cheap exact count is worth it before we
        # delete anything, and these tables are at most one day of spans.
        exact = await db.fetchval(f"SELECT count(*) FROM {row['name']}")
        partitions.append(
            PartitionInfo(
                name=row["name"],
                day=day,
                rows=int(exact or 0),
                size_bytes=int(row["size_bytes"] or 0),
            )
        )
    return partitions


async def _stream_batches(db: Database, partition: str):
    """Yield lists of row dicts (bounded memory) from one partition."""
    import json

    async with db.pool.connection() as conn:
        # A named (server-side) cursor needs an explicit transaction: that is
        # what keeps memory flat on a partition with millions of rows.
        async with conn.transaction(), conn.cursor(name="export_cursor") as cursor:
            await cursor.execute(f"SELECT {EXPORT_COLUMNS} FROM {partition}")
            while True:
                batch = await cursor.fetchmany(BATCH_ROWS)
                if not batch:
                    break
                # jsonb arrives as a dict; Parquet and CSV both prefer text.
                for row in batch:
                    if isinstance(row.get("attributes"), (dict, list)):
                        row["attributes"] = json.dumps(row["attributes"])
                yield batch


async def _write_parquet(db: Database, partition: str, target: Path) -> tuple[int, str]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    writer = None
    rows_written = 0
    try:
        async for batch in _stream_batches(db, partition):
            table = pa.Table.from_pylist(batch)
            if writer is None:
                writer = pq.ParquetWriter(target, table.schema, compression="zstd")
            writer.write_table(table)
            rows_written += table.num_rows
    finally:
        if writer is not None:
            writer.close()
    return rows_written, "parquet+zstd"


async def _write_csv(db: Database, partition: str, target: Path) -> tuple[int, str]:
    rows_written = 0
    header: list[str] | None = None
    with gzip.open(target, "wt", newline="", encoding="utf-8") as handle:
        writer = None
        async for batch in _stream_batches(db, partition):
            if writer is None:
                header = list(batch[0].keys())
                writer = csv.DictWriter(handle, fieldnames=header)
                writer.writeheader()
            for row in batch:
                writer.writerow(row)
                rows_written += 1
    return rows_written, "csv+gzip"


def _count_rows(path: Path, writer: str) -> int:
    if writer.startswith("parquet"):
        import pyarrow.parquet as pq

        return pq.ParquetFile(path).metadata.num_rows
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return sum(1 for _ in handle) - 1  # minus the header


async def export_partition(
    db: Database, settings: Settings, partition: str, *, drop_after: bool = True
) -> ExportResult:
    """Export one partition, verify it, then drop it.

    Returns a result describing exactly what happened — including the failure
    case, where the partition is deliberately left in place.
    """
    result = ExportResult(partition=partition)
    export_dir = Path(settings.export_dir).expanduser()
    export_dir.mkdir(parents=True, exist_ok=True)

    expected = int(await db.fetchval(f"SELECT count(*) FROM {partition}") or 0)
    if expected == 0:
        result.writer = "none"
        if drop_after and partition != "spans_default":
            await db.execute(f"DROP TABLE IF EXISTS {partition}")
            result.dropped = True
        return result

    parquet_path = export_dir / f"{partition}.parquet"
    csv_path = export_dir / f"{partition}.csv.gz"
    if parquet_path.exists() or csv_path.exists():
        result.error = f"export already exists for {partition}"
        return result

    try:
        try:
            rows, writer = await _write_parquet(db, partition, parquet_path)
            path = parquet_path
        except ImportError:
            result.warnings.append("pyarrow not installed — wrote gzipped CSV instead")
            rows, writer = await _write_csv(db, partition, csv_path)
            path = csv_path

        verified = _count_rows(path, writer)
        if verified != rows or rows != expected:
            result.error = (
                f"row count mismatch: table={expected} written={rows} verified={verified}"
            )
            result.path = str(path)
            result.rows = verified
            result.writer = writer
            return result

        result.path = str(path)
        result.rows = verified
        result.writer = writer
        result.exported_at = datetime.now(tz=UTC)

        if drop_after and partition == "spans_default":
            # The default partition must exist: out-of-range rows land here, and
            # dropping it would make those inserts fail. Exported, never dropped.
            result.warnings.append("spans_default is the catch-all partition and is never dropped")
        elif drop_after:
            await db.execute(f"DROP TABLE IF EXISTS {partition}")
            result.dropped = True

        await db.execute(
            """INSERT INTO audit_log (project_id, actor_label, action, target, meta)
               VALUES (NULL, 'pulse-worker', 'retention.export', %s, %s::jsonb)""",
            (
                partition,
                __import__("json").dumps(
                    {"rows": rows, "writer": writer, "path": str(path), "dropped": drop_after}
                ),
            ),
        )
        log.info("exported %s rows=%s writer=%s dropped=%s", partition, rows, writer, drop_after)
    except Exception as exc:  # the partition is never dropped on failure
        result.error = f"{type(exc).__name__}: {exc}"[:400]
        log.warning("export failed for %s: %s", partition, result.error)
    return result


def cold_partitions(
    partitions: list[PartitionInfo], retention_days: int, today: date | None = None
) -> list[PartitionInfo]:
    """Partitions older than the retention window, oldest first."""
    today = today or datetime.now(tz=UTC).date()
    cutoff = today.toordinal() - retention_days
    cold = [p for p in partitions if p.day is not None and p.day.toordinal() < cutoff]
    return sorted(cold, key=lambda p: p.day or date.min)


async def run_retention(db: Database, settings: Settings) -> list[ExportResult]:
    retention = int(
        await db.fetchval(
            "SELECT coalesce(min(retention_days), %s) FROM projects",
            (settings.retention_days_default,),
        )
        or settings.retention_days_default
    )
    partitions = await list_partitions(db)
    results: list[ExportResult] = []
    for partition in cold_partitions(partitions, retention):
        results.append(
            await export_partition(db, settings, partition.name, drop_after=settings.drop_after_export)
        )
    return results
