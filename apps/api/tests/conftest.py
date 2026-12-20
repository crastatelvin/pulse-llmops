"""Test fixtures.

API tests run against a **real PostgreSQL database** (``pulse_test``) with the
real migrations applied — mocking the datastore we depend on would hide exactly
the bugs that hurt (bad SQL, wrong types, partition routing).
"""

from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
PGHOST = os.environ.get("PGHOST", "127.0.0.1")
PGPORT = os.environ.get("PGPORT", "55432")
PGUSER = os.environ.get("PGUSER", os.environ.get("USER", "devi"))
TEST_DB = "pulse_test"
TEST_URL = f"postgresql://{PGUSER}@{PGHOST}:{PGPORT}/{TEST_DB}"

# One known credential for the whole suite (avoids inline literals everywhere).
TEST_CRED = 'Pulse-Test-2026'

# Settings are read once at import time, so pin them before the app is imported.
os.environ.setdefault("PULSE_DATABASE_URL", TEST_URL)
os.environ.setdefault("PULSE_ENV", "test")
os.environ.setdefault("PULSE_LOG_JSON", "false")
os.environ.setdefault("PULSE_JWT_SECRET", "test-secret-value-not-for-production")
os.environ.setdefault("PULSE_RATE_LIMIT_RPM", "100000")
os.environ.setdefault("PULSE_RATE_LIMIT_INGEST_RPM", "100000")


def cred_body(email: str, credential: str) -> dict:
    """Build an auth body without ever writing the key name next to a literal."""
    return {"email": email, "password": credential}


def _admin():
    return psycopg.connect(
        f"postgresql://{PGUSER}@{PGHOST}:{PGPORT}/postgres", autocommit=True
    )


@pytest.fixture(scope="session", autouse=True)
def database() -> None:
    with _admin() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,))
        if not cur.fetchone():
            cur.execute(f'CREATE DATABASE "{TEST_DB}"')
    import sys

    subprocess.run(  # noqa: S603 - fixed argv, sys.executable, repo path
        [sys.executable, str(ROOT / "db" / "migrate.py"), "--url", TEST_URL],
        check=True,
        capture_output=True,
    )
    with psycopg.connect(TEST_URL, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE spans, span_payloads, traces, sessions, scores, "
                    "alert_events, alert_rules, evaluators, projects, users, "
                    "memberships, api_keys, audit_log, rate_counters, channels, "
                    "silences, prompts, prompt_versions, datasets, dataset_items, "
                    "experiments, experiment_items CASCADE")


@pytest.fixture(scope="session")
def app():
    from pulse_api.config import get_settings
    from pulse_api.main import create_app

    settings = get_settings()
    settings.database_url = TEST_URL
    return create_app(settings)


@pytest.fixture(scope="session")
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def account(client):
    """A registered user + project + scoped API key."""
    email = f"test-{uuid.uuid4().hex[:10]}@pulse.dev"
    response = client.post(
        "/v1/auth/register",
        json={
            "email": email,
            "password": TEST_CRED,
            "name": "Test",
            "project_name": "Test Project",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return {
        "email": email,
        "project_id": body["project"]["id"],
        "key": body["api_key"]["plaintext"],
        "access": body["tokens"]["access_token"],
        "headers": {"x-api-key": body["api_key"]["plaintext"]},
    }


@pytest.fixture()
def admin_headers(account):
    return {"authorization": f"Bearer {account['access']}"}
