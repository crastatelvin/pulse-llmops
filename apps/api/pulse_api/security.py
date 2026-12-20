"""Password hashing, JWT sessions, API keys and role→scope mapping."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from .config import Settings

_hasher = PasswordHasher(time_cost=2, memory_cost=64 * 1024, parallelism=2)

KEY_PREFIX = "pulse"
ROLES = ("owner", "admin", "member", "viewer")
SCOPES = ("read", "write", "ingest", "admin")

ROLE_SCOPES: dict[str, set[str]] = {
    "owner": {"read", "write", "ingest", "admin"},
    "admin": {"read", "write", "ingest", "admin"},
    "member": {"read", "write", "ingest"},
    "viewer": {"read"},
}


# --- passwords -------------------------------------------------------------
def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, stored: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except (VerifyMismatchError, Exception):
        return False


def password_problems(password: str) -> list[str]:
    problems = []
    if len(password) < 10:
        problems.append("must be at least 10 characters")
    if password.lower() == password:
        problems.append("must contain an uppercase letter")
    if not any(c.isdigit() for c in password):
        problems.append("must contain a digit")
    return problems


# --- JWT -------------------------------------------------------------------
@dataclass
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int
    token_type: str = "bearer"


def _encode(payload: dict[str, Any], settings: Settings, ttl_s: int) -> str:
    now = datetime.now(tz=UTC)
    body = {
        **payload,
        "iss": settings.jwt_issuer,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_s)).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(body, settings.jwt_secret, algorithm="HS256")


def issue_tokens(
    user_id: str, project_id: str, role: str, settings: Settings, email: str = ""
) -> TokenPair:
    access = _encode(
        {"sub": user_id, "pid": project_id, "role": role, "type": "access", "email": email},
        settings,
        settings.access_ttl_s,
    )
    refresh = _encode(
        {"sub": user_id, "pid": project_id, "role": role, "type": "refresh"},
        settings,
        settings.refresh_ttl_s,
    )
    return TokenPair(access_token=access, refresh_token=refresh, expires_in=settings.access_ttl_s)


def decode_token(token: str, settings: Settings, expected: str = "access") -> dict[str, Any]:
    """Decode and validate a JWT. Raises ``jwt.PyJWTError`` on any problem."""
    payload = jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=["HS256"],
        issuer=settings.jwt_issuer,
        options={"require": ["exp", "iat", "iss", "sub"]},
    )
    if payload.get("type") != expected:
        raise jwt.InvalidTokenError(f"expected {expected} token")
    return payload


# --- API keys --------------------------------------------------------------
@dataclass
class GeneratedKey:
    plaintext: str
    prefix: str
    digest: str


def generate_api_key() -> GeneratedKey:
    prefix = secrets.token_hex(4)          # 8 chars, safe to store and display
    secret = secrets.token_hex(24)
    plaintext = f"{KEY_PREFIX}_{prefix}_{secret}"
    return GeneratedKey(plaintext=plaintext, prefix=prefix, digest=_digest(secret))


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def parse_api_key(plaintext: str) -> tuple[str, str] | None:
    """Return ``(prefix, secret)`` or ``None`` when the shape is wrong."""
    # The secret is base64url-ish and may contain underscores, so split only twice.
    parts = plaintext.strip().split("_", 2)
    if len(parts) != 3 or parts[0] != KEY_PREFIX or not parts[1] or not parts[2]:
        return None
    return parts[1], parts[2]


def verify_api_key(plaintext: str, digest: str) -> bool:
    parsed = parse_api_key(plaintext)
    if not parsed:
        return False
    return hmac.compare_digest(_digest(parsed[1]), digest)


# --- principal -------------------------------------------------------------
@dataclass
class Principal:
    project_id: str
    scopes: set[str] = field(default_factory=set)
    user_id: str | None = None
    role: str | None = None
    key_id: str | None = None
    via: str = "jwt"
    email: str = ""

    @property
    def label(self) -> str:
        return self.email or (f"key:{self.key_id}" if self.key_id else "anonymous")

    def has(self, scope: str) -> bool:
        return scope in self.scopes or "admin" in self.scopes

    def can_write(self) -> bool:
        return self.has("write") or "admin" in self.scopes

    def require(self, scope: str) -> None:
        if not self.has(scope):
            from .errors import forbidden

            raise forbidden(f"This credential is missing the '{scope}' scope")
