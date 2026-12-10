"""Application errors rendered as RFC 9457 Problem Details (``application/problem+json``)."""

from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_JSON = "application/problem+json"


class AppError(Exception):
    """Base for errors that are safe to show to API clients."""

    status: int = 400
    code: str = "bad-request"
    title: str = "Bad request"
    headers: dict[str, str] | None = None

    def __init__(self, detail: str | None = None, **extra: Any) -> None:
        super().__init__(detail or self.title)
        self.detail = detail
        self.extra = extra


class NotFoundError(AppError):
    status, code, title = 404, "not-found", "Not found"


class ConflictError(AppError):
    status, code, title = 409, "conflict", "Conflict"


class StaleVersionError(ConflictError):
    """The row changed after the client read it. See ``core.db.VersionMixin``."""

    code = "stale-version"

    def __init__(self, what: str = "This") -> None:
        super().__init__(f"{what} changed after you opened it. Reload to see the changes, then make yours again.")


class TooManyError(AppError):
    """More is asked for at once than the company may have. Waiting helps."""

    status, code, title = 429, "too-many", "Too many at once"


class InvalidError(AppError):
    """The request is well formed but breaks a rule that only the data can tell (an agent that is switched off)."""

    status, code, title = 422, "invalid", "Not valid"


class UnauthorizedError(AppError):
    status, code, title = 401, "unauthorized", "Unauthorized"
    headers = {"WWW-Authenticate": "Bearer"}  # noqa: RUF012 (a constant, never mutated)


class ForbiddenError(AppError):
    status, code, title = 403, "forbidden", "Forbidden"


class UnavailableError(AppError):
    """Something this request needs is not answering right now. Trying again later can help."""

    status, code, title = 503, "unavailable", "Unavailable"


def problem(
    *,
    status: int,
    code: str,
    title: str,
    detail: str | None = None,
    instance: str | None = None,
    request_id: str | None = None,
    headers: dict[str, str] | None = None,
    **extra: Any,
) -> JSONResponse:
    body: dict[str, Any] = {"type": f"/problems/{code}", "title": title, "status": status}
    if detail:
        body["detail"] = detail
    if instance:
        body["instance"] = instance
    if request_id:
        body["request_id"] = request_id
    body.update(extra)
    return JSONResponse(jsonable_encoder(body), status_code=status, media_type=PROBLEM_JSON, headers=headers)


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


async def _app_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    return problem(
        status=exc.status,
        code=exc.code,
        title=exc.title,
        detail=exc.detail,
        instance=request.url.path,
        request_id=_request_id(request),
        headers=exc.headers,
        **exc.extra,
    )


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return problem(
        status=422,
        code="validation-error",
        title="Request is not valid",
        detail="One or more fields are missing or invalid.",
        instance=request.url.path,
        request_id=_request_id(request),
        errors=errors,
    )


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    phrase = HTTPStatus(exc.status_code).phrase
    detail = exc.detail if isinstance(exc.detail, str) and exc.detail != phrase else None
    return problem(
        status=exc.status_code,
        code=phrase.lower().replace(" ", "-"),
        title=phrase,
        detail=detail,
        instance=request.url.path,
        request_id=_request_id(request),
        headers=dict(exc.headers) if exc.headers else None,
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    # Unhandled exceptions become a 500 in RequestContextMiddleware, so the response still carries the request id.
