"""Centralized exception handling.

Defines custom application exceptions and registers FastAPI exception
handlers returning the standard ``ApiResponse`` envelope for every error.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.schemas.common import ApiResponse

logger = logging.getLogger(__name__)


# ── Base exception ───────────────────────────────────────────────────────────


class AppException(Exception):
    """Base application exception.

    All custom exceptions inherit from this so they can be caught by
    a single handler.

    Attributes:
        status_code: HTTP status code to return.
        detail: Human-readable error message.
        error_code: Machine-readable error identifier.
    """

    def __init__(
        self,
        status_code: int = 500,
        detail: str = "Internal server error",
        error_code: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.detail = detail
        self.error_code = error_code or f"ERR_{status_code}"
        self.headers = headers
        super().__init__(detail)


# ── Concrete exceptions ─────────────────────────────────────────────────────


class NotFoundException(AppException):
    """Resource not found (404)."""

    def __init__(self, detail: str = "Resource not found", error_code: str | None = None) -> None:
        super().__init__(status_code=404, detail=detail, error_code=error_code or "NOT_FOUND")


class BadRequestException(AppException):
    """Malformed or invalid request (400)."""

    def __init__(self, detail: str = "Bad request", error_code: str | None = None) -> None:
        super().__init__(status_code=400, detail=detail, error_code=error_code or "BAD_REQUEST")


class UnauthorizedException(AppException):
    """Missing or invalid credentials (401)."""

    def __init__(self, detail: str = "Not authenticated", error_code: str | None = None) -> None:
        super().__init__(
            status_code=401,
            detail=detail,
            error_code=error_code or "UNAUTHORIZED",
            headers={"WWW-Authenticate": "Bearer"},
        )


class ForbiddenException(AppException):
    """Insufficient permissions (403)."""

    def __init__(self, detail: str = "Forbidden", error_code: str | None = None) -> None:
        super().__init__(status_code=403, detail=detail, error_code=error_code or "FORBIDDEN")


class ConflictException(AppException):
    """Conflicting state (409) — e.g. duplicate resource."""

    def __init__(self, detail: str = "Conflict", error_code: str | None = None) -> None:
        super().__init__(status_code=409, detail=detail, error_code=error_code or "CONFLICT")


class ValidationException(AppException):
    """Custom validation error (422)."""

    def __init__(self, detail: str = "Validation error", error_code: str | None = None) -> None:
        super().__init__(status_code=422, detail=detail, error_code=error_code or "VALIDATION_ERROR")


# ── Handler registration ────────────────────────────────────────────────────


def _build_error_body(code: str, message: str) -> dict[str, Any]:
    """Build a consistent ``ApiResponse`` error envelope."""
    return ApiResponse[None].fail(code=code, message=message).model_dump()


def register_exception_handlers(app: FastAPI) -> None:
    """Register custom exception handlers on the FastAPI application.

    Call this once in ``main.py`` after creating the app instance.
    """

    @app.exception_handler(AppException)
    async def app_exception_handler(_request: Request, exc: AppException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_build_error_body(exc.error_code, exc.detail),
            headers=exc.headers,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = str(exc.detail) if exc.detail else "HTTP error"
        return JSONResponse(
            status_code=exc.status_code,
            content=_build_error_body(f"HTTP_{exc.status_code}", detail),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        first = errors[0] if errors else None
        if first:
            loc = ".".join(str(part) for part in first.get("loc", ()))
            msg = f"{loc}: {first.get('msg', 'Invalid value')}" if loc else str(first.get("msg", "Invalid value"))
        else:
            msg = "Request validation error"
        return JSONResponse(
            status_code=422,
            content=_build_error_body("VALIDATION_ERROR", msg),
        )

    @app.exception_handler(IntegrityError)
    async def integrity_error_handler(_request: Request, exc: IntegrityError) -> JSONResponse:
        logger.warning("Database integrity error: %s", exc)
        return JSONResponse(
            status_code=409,
            content=_build_error_body("CONFLICT", "A database conflict occurred (duplicate or invalid reference)"),
        )

    @app.exception_handler(OperationalError)
    async def operational_error_handler(_request: Request, exc: OperationalError) -> JSONResponse:
        logger.error("Database operational error: %s", exc)
        return JSONResponse(
            status_code=503,
            content=_build_error_body("SERVICE_UNAVAILABLE", "Database service is temporarily unavailable"),
        )

    @app.exception_handler(SQLAlchemyTimeoutError)
    async def sqlalchemy_timeout_error_handler(_request: Request, exc: SQLAlchemyTimeoutError) -> JSONResponse:
        logger.error("Database timeout error: %s", exc)
        return JSONResponse(
            status_code=503,
            content=_build_error_body("SERVICE_UNAVAILABLE", "Database request timed out"),
        )

    @app.exception_handler(TimeoutError)
    async def timeout_error_handler(_request: Request, exc: TimeoutError) -> JSONResponse:
        logger.error("Request timeout error: %s", exc)
        return JSONResponse(
            status_code=503,
            content=_build_error_body("SERVICE_UNAVAILABLE", "The request timed out; please try again later"),
        )

    @app.exception_handler(SQLAlchemyError)
    async def sqlalchemy_error_handler(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.exception("Unhandled database error: %s", exc)
        return JSONResponse(
            status_code=500,
            content=_build_error_body("DATABASE_ERROR", "A database error occurred"),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception: %s", exc)
        return JSONResponse(
            status_code=500,
            content=_build_error_body("INTERNAL_SERVER_ERROR", "An unexpected error occurred"),
        )
