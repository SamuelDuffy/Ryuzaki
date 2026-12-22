"""Error schema and status codes (outline 12.6).

Every error body is `ErrorResponse`. Validation details carry only the field
location and error type, never the submitted value (it could be message text).
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from .log_redaction import SafeStr
from .request_id import current_request_id

log = logging.getLogger("ryuzaki_api.errors")


class ErrorDetail(BaseModel):
    loc: list[str | int]
    type: str


class ErrorResponse(BaseModel):
    code: str
    message: str
    request_id: str
    details: list[ErrorDetail] | None = None


class ApiError(Exception):
    """Raised by routes; rendered as ErrorResponse. `message` must not contain user content."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


def not_found() -> ApiError:
    # Same body for missing, expired and not-owned resources (do not leak existence).
    return ApiError(404, "not_found", "Resource not found.")


_STATUS_CODES = {
    400: "malformed_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    416: "range_not_satisfiable",
    422: "unusable_content",
    429: "rate_limited",
    503: "unavailable",
}


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI `responses` entries for the given error statuses."""
    return {
        s: {"model": ErrorResponse, "description": _STATUS_CODES.get(s, "internal_error")}
        for s in statuses
    }


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: list[ErrorDetail] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body = ErrorResponse(
        code=code, message=message, request_id=current_request_id(), details=details
    )
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(exclude_none=True),
        headers=headers,
    )


def install_error_handlers(app: FastAPI) -> None:
    async def api_error(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ApiError)
        return error_response(exc.status_code, exc.code, exc.message)

    async def http_error(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, StarletteHTTPException)
        code = _STATUS_CODES.get(exc.status_code, "error")
        # Starlette/FastAPI default detail strings are generic; never forward custom ones.
        return error_response(exc.status_code, code, code.replace("_", " ").capitalize() + ".")

    async def validation_error(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, RequestValidationError)
        details = [
            ErrorDetail(loc=[p for p in err.get("loc", ()) if isinstance(p, str | int)], type=t)
            for err in exc.errors()
            for t in [str(err.get("type", "invalid"))]
        ]
        # 12.6: malformed request shape is 400; 422 is reserved for unusable contents.
        return error_response(400, "malformed_request", "Request is malformed.", details)

    async def unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled error type=%s", SafeStr(type(exc).__name__))
        return error_response(500, "internal_error", "Internal error.")

    app.add_exception_handler(ApiError, api_error)
    app.add_exception_handler(StarletteHTTPException, http_error)
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(Exception, unhandled)
