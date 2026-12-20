"""Registration, login, refresh, project switch."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, Field

from ..config import Settings
from ..db import Database
from ..deps import get_database, get_principal, settings_dep
from ..errors import bad_request, conflict, unauthorized
from ..repo import auth as auth_repo
from ..security import (
    ROLE_SCOPES,
    Principal,
    decode_token,
    issue_tokens,
    password_problems,
    verify_password,
)

router = APIRouter(prefix="/v1/auth", tags=["auth"])
log = logging.getLogger("pulse.auth")


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)
    name: str = Field(default="", max_length=120)
    project_name: str = Field(default="Default", max_length=120)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class RefreshIn(BaseModel):
    refresh_token: str


class SwitchIn(BaseModel):
    project_id: str


def _token_body(pair) -> dict:
    return {
        "access_token": pair.access_token,
        "refresh_token": pair.refresh_token,
        "expires_in": pair.expires_in,
        "token_type": pair.token_type,
    }


@router.post("/register", status_code=201)
async def register(
    body: RegisterIn,
    db: Database = Depends(get_database),
    settings: Settings = Depends(settings_dep),
) -> dict:
    problems = password_problems(body.password)
    if problems:
        raise bad_request("Password " + "; ".join(problems))

    user = await auth_repo.create_user(db, body.email, body.name, body.password)
    if user is None:
        raise conflict("An account with that email already exists")
    project = await auth_repo.create_project(db, body.project_name, owner_id=user["id"])
    key_row, plaintext = await auth_repo.create_api_key(
        db, project["id"], "default ingest key", ["read", "write", "ingest"], user["id"]
    )
    await auth_repo.audit(
        db, project["id"], user["id"], user["email"], "project.create", project["slug"],
        {"name": project["name"]},
    )
    await auth_repo.touch_login(db, user["id"])
    pair = issue_tokens(user["id"], project["id"], "owner", settings, user["email"])
    log.info("registered user=%s project=%s", user["id"], project["id"])
    return {
        "user": {"id": user["id"], "email": user["email"], "name": user["name"]},
        "project": project,
        "api_key": {"plaintext": plaintext, "prefix": key_row["prefix"], "scopes": key_row["scopes"]},
        "tokens": _token_body(pair),
    }


@router.post("/login")
async def login(
    body: LoginIn,
    db: Database = Depends(get_database),
    settings: Settings = Depends(settings_dep),
) -> dict:
    user = await auth_repo.get_user_by_email(db, body.email)
    if user is None or not user.get("is_active"):
        raise unauthorized("Invalid credentials")
    if not verify_password(body.password, user["password_hash"]):
        raise unauthorized("Invalid credentials")
    projects = await auth_repo.list_projects(db, user["id"])
    if not projects:
        project = await auth_repo.create_project(db, "Default", owner_id=user["id"])
        projects = [{**project, "role": "owner"}]
    active = projects[0]
    await auth_repo.touch_login(db, user["id"])
    pair = issue_tokens(user["id"], active["id"], active["role"], settings, user["email"])
    return {
        "user": {"id": user["id"], "email": user["email"], "name": user["name"]},
        "project": active,
        "projects": [{k: p[k] for k in ("id", "name", "slug", "role")} for p in projects],
        "tokens": _token_body(pair),
    }


@router.post("/refresh")
async def refresh(
    body: RefreshIn,
    db: Database = Depends(get_database),
    settings: Settings = Depends(settings_dep),
) -> dict:
    try:
        payload = decode_token(body.refresh_token, settings, expected="refresh")
    except Exception as exc:
        raise unauthorized(f"Invalid refresh token: {exc}") from exc
    user_id, project_id = payload["sub"], payload.get("pid", "")
    member = await auth_repo.membership(db, project_id, user_id)
    if member is None:
        raise unauthorized("Membership no longer exists")
    user = await auth_repo.get_user(db, user_id)
    pair = issue_tokens(user_id, project_id, member["role"], settings, (user or {}).get("email", ""))
    return {"tokens": _token_body(pair)}


@router.post("/switch")
async def switch(
    body: SwitchIn,
    principal: Principal = Depends(get_principal),
    db: Database = Depends(get_database),
    settings: Settings = Depends(settings_dep),
) -> dict:
    if principal.user_id is None:
        raise bad_request("Only user sessions can switch projects")
    member = await auth_repo.membership(db, body.project_id, principal.user_id)
    if member is None:
        raise unauthorized("Not a member of that project")
    pair = issue_tokens(
        principal.user_id, body.project_id, member["role"], settings, principal.email
    )
    return {"tokens": _token_body(pair), "role": member["role"], "scopes": sorted(ROLE_SCOPES[member["role"]])}


@router.get("/me")
async def me(
    principal: Principal = Depends(get_principal),
    db: Database = Depends(get_database),
) -> dict:
    out: dict = {
        "project_id": principal.project_id,
        "via": principal.via,
        "scopes": sorted(principal.scopes),
        "role": principal.role,
    }
    if principal.user_id:
        user = await auth_repo.get_user(db, principal.user_id)
        out["user"] = user
        out["projects"] = [
            {k: p[k] for k in ("id", "name", "slug", "role")}
            for p in await auth_repo.list_projects(db, principal.user_id)
        ]
    return out


@router.post("/logout")
async def logout() -> dict:
    """Tokens are stateless; the client drops them. Present for symmetry and audit."""
    return {"ok": True}
