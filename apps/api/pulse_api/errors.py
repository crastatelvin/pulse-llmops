"""Error types and RFC 9457 ``problem+json`` handlers."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import ORJSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("pulse.errors")

PROBLEM_JSON = "application/problem+json"


class Problem(Exception):
    """An error that renders as ``application/problem+json``."""

    def __init__(
        self,
        status: int,
        title: str,
        detail: str = "",
        *,
        type_: str = "about:blank",
        extra: dict[str, Any] | None = None,
    ) -> None:
        self.status = status
        self.title = title
        self.detail = detail
        self.type = type_
        self.extra = extra or {}
        super().__init__(f"{title}: {detail}" if detail else title)


def not_found(what: str) -> Problem:
    return Problem(404, "Not found", f"{what} does not exist")


def forbidden(detail: str = "Insufficient scope") -> Problem:
    return Problem(403, "Forbidden", detail)


def unauthorized(detail: str = "Authentication required") -> Problem:
    return Problem(401, "Unauthorized", detail, extra={"www_authenticate": "Bearer"})


def bad_request(detail: str) -> Problem:
    return Problem(400, "Bad request", detail)


def conflict(detail: str) -> Problem:
    return Problem(409, "Conflict", detail)


def too_many(detail: str = "Rate limit exceeded", retry_after: int = 60) -> Problem:
    return Problem(429, "Too many requests", detail, extra={"retry_after": retry_after})


def _payload(
    status: int, title: str, detail: str, type_: str, extra: dict[str, Any]
) -> dict[str, Any]:
    body: dict[str, Any] = {"type": type_, "title": title, "status": status}
    if detail:
        body["detail"] = detail
    body.update({k: v for k, v in extra.items() if k != "retry_after"})
    return body


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(Problem)
    async def _problem(_: Request, exc: Problem) -> ORJSONResponse:
        headers = {}
        if "retry_after" in exc.extra:
            headers["Retry-After"] = str(exc.extra["retry_after"])
        if "www_authenticate" in exc.extra:
            headers["WWW-Authenticate"] = exc.extra["www_authenticate"]
        return ORJSONResponse(
            _payload(exc.status, exc.title, exc.detail, exc.type, exc.extra),
            status_code=exc.status,
            headers=headers,
            media_type=PROBLEM_JSON,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> ORJSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else ""
        return ORJSONResponse(
            _payload(exc.status_code, "HTTP error", detail, "about:blank", {}),
            status_code=exc.status_code,
            media_type=PROBLEM_JSON,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> ORJSONResponse:
        errors = []
        for err in exc.errors():
            loc = ".".join(str(p) for p in err.get("loc", ()) if p != "body")
            errors.append({"field": loc, "message": err.get("msg", "invalid")})
        body = _payload(422, "Validation failed", "", "about:blank", {})
        body["errors"] = errors
        return ORJSONResponse(body, status_code=422, media_type=PROBLEM_JSON)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> ORJSONResponse:
        rid = getattr(request.state, "request_id", "-")
        log.exception("unhandled error request_id=%s path=%s", rid, request.url.path)
        return ORJSONResponse(
            _payload(
                500,
                "Internal error",
                "The server hit an unexpected error.",
                "about:blank",
                {"request_id": rid},
            ),
            status_code=500,
            media_type=PROBLEM_JSON,
        )
