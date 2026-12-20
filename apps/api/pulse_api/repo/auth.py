"""Users, projects, memberships, API keys, audit."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from ..db import Database
from ..security import GeneratedKey, generate_api_key, hash_password

SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(value: str) -> str:
    return SLUG_RE.sub("-", value.strip().lower()).strip("-") or "project"


# --- users -----------------------------------------------------------------
async def create_user(db: Database, email: str, name: str, password: str) -> dict | None:
    return await db.fetchone(
        """INSERT INTO users (email, name, password_hash)
           VALUES (%s, %s, %s)
           ON CONFLICT (email) DO NOTHING
           RETURNING id::text, email, name, created_at""",
        (email.strip().lower(), name.strip(), hash_password(password)),
    )


async def get_user_by_email(db: Database, email: str) -> dict | None:
    return await db.fetchone(
        "SELECT id::text, email, name, password_hash, is_active FROM users WHERE email = %s",
        (email.strip().lower(),),
    )


async def get_user(db: Database, user_id: str) -> dict | None:
    return await db.fetchone(
        "SELECT id::text, email, name, is_active, created_at, last_login_at FROM users WHERE id = %s::uuid",
        (user_id,),
    )


async def touch_login(db: Database, user_id: str) -> None:
    await db.execute("UPDATE users SET last_login_at = now() WHERE id = %s::uuid", (user_id,))


# --- projects --------------------------------------------------------------
async def create_project(
    db: Database, name: str, owner_id: str | None = None, slug: str | None = None
) -> dict:
    base = slugify(slug or name)
    row = None
    for attempt in range(6):
        candidate = base if attempt == 0 else f"{base}-{uuid.uuid4().hex[:6]}"
        row = await db.fetchone(
            """INSERT INTO projects (name, slug) VALUES (%s, %s)
               ON CONFLICT (slug) DO NOTHING
               RETURNING id::text, name, slug, retention_days, capture_mode, pii_policy,
                         budget_usd, created_at""",
            (name.strip() or "Project", candidate),
        )
        if row:
            break
    if row is None:
        raise RuntimeError("could not allocate a unique project slug")
    if owner_id:
        await db.execute(
            "INSERT INTO memberships (project_id, user_id, role) VALUES (%s::uuid, %s::uuid, 'owner') "
            "ON CONFLICT DO NOTHING",
            (row["id"], owner_id),
        )
    return row


async def list_projects(db: Database, user_id: str) -> list[dict]:
    return await db.fetch(
        """SELECT p.id::text, p.name, p.slug, p.retention_days, p.capture_mode, p.pii_policy,
                  p.budget_usd, p.created_at, m.role,
                  (SELECT count(*) FROM spans s WHERE s.project_id = p.id
                     AND s.start_time > now() - interval '24 hours') AS spans_24h
           FROM projects p
           JOIN memberships m ON m.project_id = p.id
           WHERE m.user_id = %s::uuid
           ORDER BY p.created_at ASC""",
        (user_id,),
    )


async def get_project(db: Database, project_id: str) -> dict | None:
    return await db.fetchone(
        """SELECT id::text, name, slug, retention_days, capture_mode, pii_policy,
                  budget_usd, created_at
           FROM projects WHERE id = %s::uuid""",
        (project_id,),
    )


async def update_project(db: Database, project_id: str, fields: dict[str, Any]) -> dict | None:
    allowed = {"name", "retention_days", "capture_mode", "pii_policy", "budget_usd"}
    sets = [f"{k} = %s" for k in fields if k in allowed]
    params = [fields[k] for k in fields if k in allowed]
    if not sets:
        return await get_project(db, project_id)
    params.append(project_id)
    return await db.fetchone(
        f"""UPDATE projects SET {", ".join(sets)} WHERE id = %s::uuid
            RETURNING id::text, name, slug, retention_days, capture_mode, pii_policy,
                      budget_usd, created_at""",
        params,
    )


async def membership(db: Database, project_id: str, user_id: str) -> dict | None:
    return await db.fetchone(
        "SELECT role FROM memberships WHERE project_id = %s::uuid AND user_id = %s::uuid",
        (project_id, user_id),
    )


async def list_members(db: Database, project_id: str) -> list[dict]:
    return await db.fetch(
        """SELECT u.id::text AS user_id, u.email, u.name, m.role, m.created_at
           FROM memberships m JOIN users u ON u.id = m.user_id
           WHERE m.project_id = %s::uuid ORDER BY m.created_at""",
        (project_id,),
    )


# --- api keys --------------------------------------------------------------
async def create_api_key(
    db: Database, project_id: str, name: str, scopes: list[str], created_by: str | None
) -> tuple[dict, str]:
    key: GeneratedKey = generate_api_key()
    row = await db.fetchone(
        """INSERT INTO api_keys (project_id, name, prefix, digest, scopes, created_by)
           VALUES (%s::uuid, %s, %s, %s, %s, %s)
           RETURNING id::text, name, prefix, scopes, created_at, expires_at""",
        (project_id, name.strip() or "key", key.prefix, key.digest, scopes, created_by),
    )
    assert row is not None
    return row, key.plaintext


async def list_api_keys(db: Database, project_id: str) -> list[dict]:
    return await db.fetch(
        """SELECT id::text, name, prefix, scopes, created_at, last_used_at, expires_at, revoked_at
           FROM api_keys WHERE project_id = %s::uuid ORDER BY created_at DESC""",
        (project_id,),
    )


async def find_api_key(db: Database, prefix: str) -> dict | None:
    return await db.fetchone(
        """SELECT id::text, project_id::text, digest, scopes, expires_at, revoked_at
           FROM api_keys WHERE prefix = %s""",
        (prefix,),
    )


async def touch_api_key(db: Database, key_id: str) -> None:
    await db.execute("UPDATE api_keys SET last_used_at = now() WHERE id = %s::uuid", (key_id,))


async def revoke_api_key(db: Database, project_id: str, key_id: str) -> bool:
    row = await db.fetchone(
        """UPDATE api_keys SET revoked_at = now()
           WHERE id = %s::uuid AND project_id = %s::uuid AND revoked_at IS NULL
           RETURNING id""",
        (key_id, project_id),
    )
    return row is not None


# --- audit -----------------------------------------------------------------
async def audit(
    db: Database,
    project_id: str | None,
    actor_id: str | None,
    actor_label: str,
    action: str,
    target: str = "",
    meta: dict[str, Any] | None = None,
) -> None:
    await db.execute(
        """INSERT INTO audit_log (project_id, actor_id, actor_label, action, target, meta)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (
            project_id,
            actor_id,
            actor_label,
            action,
            target,
            json.dumps(meta or {}),
        ),
    )


async def list_audit(db: Database, project_id: str, limit: int = 100) -> list[dict]:
    return await db.fetch(
        """SELECT id, actor_label, action, target, meta, ts
           FROM audit_log WHERE project_id = %s::uuid ORDER BY id DESC LIMIT %s""",
        (project_id, limit),
    )
