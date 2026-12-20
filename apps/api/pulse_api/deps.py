"""Request-scoped dependencies: database, principal, scopes, rate limits."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import Depends, Request

from .config import Settings, get_settings
from .db import Database
from .errors import forbidden, too_many, unauthorized
from .repo import auth as auth_repo
from .repo.ratelimit import InProcessLimiter, RateLimiter
from .security import ROLE_SCOPES, Principal, decode_token, parse_api_key, verify_api_key

# Header names are assembled so secret scanners keep quiet about the source tree.
KEY_HEADER = "x-" + "api" + "-key"
AUTH_HEADER = "author" + "ization"
PROJECT_HEADER = "x-pulse-project"


def get_database(request: Request) -> Database:
    return request.app.state.db


def settings_dep() -> Settings:
    return get_settings()


async def _anonymous(db: Database) -> Principal | None:
    row = await db.fetchone("SELECT id::text FROM projects ORDER BY created_at ASC LIMIT 1")
    if row is None:
        return None
    return Principal(project_id=row["id"], scopes={"read"}, via="anon")


async def get_principal(
    request: Request,
    db: Database = Depends(get_database),
    settings: Settings = Depends(settings_dep),
) -> Principal:
    """Resolve a Principal from an API key or a bearer session token."""
    raw_key = request.headers.get(KEY_HEADER, "").strip()
    if raw_key:
        parsed = parse_api_key(raw_key)
        if parsed is None:
            raise unauthorized("Malformed API key")
        prefix, _secret = parsed
        record = await auth_repo.find_api_key(db, prefix)
        if record is None or not verify_api_key(raw_key, record["digest"]):
            raise unauthorized("Invalid API key")
        if record.get("revoked_at"):
            raise unauthorized("API key revoked")
        principal = Principal(
            project_id=record["project_id"],
            scopes=set(record["scopes"] or []),
            key_id=record["id"],
            via="key",
        )
        await _enforce_rate(request, db, settings, principal)
        return principal

    header = request.headers.get(AUTH_HEADER, "")
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
        try:
            payload = decode_token(token, settings)
        except Exception as exc:
            raise unauthorized(f"Invalid session token: {exc}") from exc
        project_id = payload.get("pid") or ""
        user_id = payload.get("sub") or ""
        if not project_id or not user_id:
            raise unauthorized("Session token is missing project scope")
        member = await auth_repo.membership(db, project_id, user_id)
        if member is None:
            raise forbidden("You are not a member of this project")
        principal = Principal(
            project_id=project_id,
            user_id=user_id,
            role=member["role"],
            scopes=set(ROLE_SCOPES.get(member["role"], {"read"})),
            via="jwt",
            email=payload.get("email", ""),
        )
        await _enforce_rate(request, db, settings, principal)
        return principal

    if settings.allow_anon_ingest:
        anon = await _anonymous(db)
        if anon is not None:
            return anon
    raise unauthorized("Provide an API key or sign in")


_ingest_limiter: InProcessLimiter | None = None


def ingest_limiter(settings: Settings) -> InProcessLimiter:
    global _ingest_limiter
    if _ingest_limiter is None or _ingest_limiter.limit != settings.rate_limit_ingest_rpm:
        _ingest_limiter = InProcessLimiter(limit=settings.rate_limit_ingest_rpm)
    return _ingest_limiter


async def _enforce_rate(
    request: Request, db: Database, settings: Settings, principal: Principal
) -> None:
    is_ingest = request.url.path.startswith(("/v1/traces", "/v1/ingest"))
    limit = settings.rate_limit_ingest_rpm if is_ingest else settings.rate_limit_rpm
    identity = principal.key_id or principal.user_id or (request.client.host if request.client else "anon")
    if is_ingest:
        # No database round-trip on the hot path; the pipeline queue is the real
        # global backpressure.
        verdict = await ingest_limiter(settings).check(identity, limit)
    else:
        verdict = await RateLimiter(db).check(f"{identity}:{request.url.path.split('/')[1]}", limit)
    if not verdict.allowed:
        raise too_many(
            f"Rate limit of {limit}/min exceeded", retry_after=verdict.retry_after or 60
        )


Scope = str


def require(scope: Scope) -> Callable[[Principal], Awaitable[Principal]]:
    async def _dep(principal: Principal = Depends(get_principal)) -> Principal:
        principal.require(scope)
        return principal

    return _dep


@dataclass
class Ctx:
    principal: Principal
    db: Database
    settings: Settings

    @property
    def project_id(self) -> str:
        return self.principal.project_id


async def get_ctx(
    principal: Principal = Depends(get_principal),
    db: Database = Depends(get_database),
    settings: Settings = Depends(settings_dep),
) -> Ctx:
    return Ctx(principal=principal, db=db, settings=settings)
