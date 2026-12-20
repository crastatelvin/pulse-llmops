#!/usr/bin/env python3
"""Idempotent SQL migrator.

Applies every ``db/migrations/*.sql`` file once, in lexical order, inside a
transaction, recording each version in ``schema_migrations``. Re-running is a
no-op. No ORM, no autogenerate — the SQL in the repository *is* the schema.

Usage:
    python db/migrate.py                # apply pending migrations
    python db/migrate.py --status       # show applied / pending
    python db/migrate.py --url postgresql://... --dir db/migrations
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

import psycopg

DEFAULT_URL = os.environ.get(
    "PULSE_DATABASE_URL", "postgresql://devi@127.0.0.1:55432/pulse_dev"
)
DEFAULT_DIR = Path(__file__).resolve().parent / "migrations"


def split_statements(sql: str) -> list[str]:
    """Split a migration file into statements on top-level semicolons.

    Handles ``$$``-quoted bodies (plpgsql functions) and single-quoted strings,
    which naive ``sql.split(';')`` breaks.
    """
    statements: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(sql)
    in_single = False
    dollar_tag: str | None = None
    while i < n:
        ch = sql[i]
        if dollar_tag:
            if sql.startswith(dollar_tag, i):
                buf.append(dollar_tag)
                i += len(dollar_tag)
                dollar_tag = None
                continue
            buf.append(ch)
            i += 1
            continue
        if in_single:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and sql[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_single = False
            i += 1
            continue
        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue
        if ch == "-" and sql.startswith("--", i):
            while i < n and sql[i] != "\n":
                i += 1
            continue
        if ch == "$":
            j = sql.find("$", i + 1)
            if j != -1:
                candidate = sql[i : j + 1]
                if candidate[1:-1].isidentifier() or candidate == "$$":
                    dollar_tag = candidate
                    buf.append(candidate)
                    i = j + 1
                    continue
            buf.append(ch)
            i += 1
            continue
        if ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def connect(url: str) -> psycopg.Connection:
    return psycopg.connect(url, autocommit=False)


def applied(conn: psycopg.Connection) -> dict[str, str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT to_regclass('schema_migrations') IS NOT NULL AS exists"
        )
        if not cur.fetchone()[0]:
            return {}
        cur.execute("SELECT version, applied_at::text FROM schema_migrations")
        return {row[0]: row[1] for row in cur.fetchall()}


def apply(conn: psycopg.Connection, directory: Path, status_only: bool = False) -> int:
    files = sorted(directory.glob("*.sql"))
    done = applied(conn)
    pending = [f for f in files if f.name not in done]

    if status_only:
        for f in files:
            mark = "applied" if f.name in done else "PENDING"
            print(f"{mark:8} {f.name}")
        return 0

    if not pending:
        print(f"database is up to date ({len(done)} migrations)")
        return 0

    with conn.cursor() as cur:
        cur.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                   version text PRIMARY KEY,
                   applied_at timestamptz NOT NULL DEFAULT now())"""
        )
    conn.commit()

    for path in pending:
        sql = path.read_text(encoding="utf-8")
        digest = hashlib.sha256(sql.encode()).hexdigest()[:12]
        statements = split_statements(sql)
        print(f"applying {path.name} ({len(statements)} statements, sha {digest})")
        with conn.transaction():
            with conn.cursor() as cur:
                for stmt in statements:
                    cur.execute(stmt)
                cur.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s)", (path.name,)
                )
    print(f"applied {len(pending)} migration(s)")
    return len(pending)


def main() -> int:
    parser = argparse.ArgumentParser(description="PULSE SQL migrator")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--dir", default=str(DEFAULT_DIR))
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()

    directory = Path(args.dir)
    if not directory.is_dir():
        print(f"migrations directory not found: {directory}", file=sys.stderr)
        return 2

    safe_url = args.url
    print(f"target: {safe_url.split('@')[-1]}")
    with connect(args.url) as conn:
        apply(conn, directory, status_only=args.status)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
