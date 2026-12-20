"""Projects, members, API keys and the audit trail."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..deps import Ctx, get_ctx
from ..errors import not_found
from ..repo import auth as auth_repo

router = APIRouter(prefix="/v1", tags=["projects"])

VALID_SCOPES = ("read", "write", "ingest", "admin")


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    capture_mode: str | None = None
    pii_policy: str | None = None
    budget_usd: float | None = Field(default=None, ge=0)


class KeyIn(BaseModel):
    name: str = Field(default="key", max_length=120)
    scopes: list[str] = Field(default_factory=lambda: ["read", "ingest"])


@router.get("/projects")
async def list_projects(ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    if ctx.principal.user_id:
        rows = await auth_repo.list_projects(ctx.db, ctx.principal.user_id)
        return {"items": rows}
    project = await auth_repo.get_project(ctx.db, ctx.project_id)
    return {"items": [project] if project else []}


@router.get("/projects/{project_id}")
async def get_project(project_id: str, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    if project_id != ctx.project_id:
        ctx.principal.require("admin")
    project = await auth_repo.get_project(ctx.db, project_id)
    if not project:
        raise not_found("Project")
    project["stats"] = await ctx.db.fetchone(
        """SELECT (SELECT count(*) FROM spans WHERE project_id = %s::uuid) AS spans,
                  (SELECT count(*) FROM traces WHERE project_id = %s::uuid) AS traces,
                  (SELECT coalesce(sum(cost_usd),0)::float8 FROM spans WHERE project_id = %s::uuid) AS cost_usd""",
        (project_id, project_id, project_id),
    )
    return project


@router.patch("/projects/{project_id}")
async def patch_project(
    project_id: str, body: ProjectPatch, ctx: Ctx = Depends(get_ctx)
) -> dict:
    ctx.principal.require("admin")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if "capture_mode" in fields and fields["capture_mode"] not in ("none", "metadata", "full"):
        fields.pop("capture_mode")
    if "pii_policy" in fields and fields["pii_policy"] not in ("off", "redact", "hash"):
        fields.pop("pii_policy")
    project = await auth_repo.update_project(ctx.db, project_id, fields)
    if not project:
        raise not_found("Project")
    # capture_mode / pii_policy are read through a short-lived cache on the
    # ingest path; drop it so a policy change takes effect on the next batch.
    from .ingest import _project_cache

    _project_cache.pop(project_id, None)
    await auth_repo.audit(
        ctx.db, project_id, ctx.principal.user_id, ctx.principal.label,
        "project.update", project["slug"], fields,
    )
    return project


@router.get("/projects/{project_id}/keys")
async def list_keys(project_id: str, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    if project_id != ctx.project_id:
        ctx.principal.require("admin")
    return {"items": await auth_repo.list_api_keys(ctx.db, project_id)}


@router.post("/projects/{project_id}/keys", status_code=201)
async def create_key(project_id: str, body: KeyIn, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("admin")
    scopes = [s for s in body.scopes if s in VALID_SCOPES] or ["read"]
    row, plaintext = await auth_repo.create_api_key(
        ctx.db, project_id, body.name, scopes, ctx.principal.user_id
    )
    await auth_repo.audit(
        ctx.db, project_id, ctx.principal.user_id, ctx.principal.label,
        "api_key.create", body.name, {"scopes": scopes},
    )
    # The plaintext value is returned exactly once, at creation time.
    return {"key": row, "plaintext": plaintext}


@router.delete("/keys/{key_id}", status_code=204)
async def revoke_key(key_id: str, ctx: Ctx = Depends(get_ctx)) -> None:
    ctx.principal.require("admin")
    ok = await auth_repo.revoke_api_key(ctx.db, ctx.project_id, key_id)
    if not ok:
        raise not_found("API key")
    await auth_repo.audit(
        ctx.db, ctx.project_id, ctx.principal.user_id, ctx.principal.label, "api_key.revoke", key_id
    )


@router.get("/projects/{project_id}/members")
async def list_members(project_id: str, ctx: Ctx = Depends(get_ctx)) -> dict:
    ctx.principal.require("read")
    return {"items": await auth_repo.list_members(ctx.db, project_id)}


@router.get("/projects/{project_id}/audit")
async def audit_trail(
    project_id: str, ctx: Ctx = Depends(get_ctx), limit: int = 100
) -> dict[str, Any]:
    ctx.principal.require("read")
    return {"items": await auth_repo.list_audit(ctx.db, project_id, limit)}
