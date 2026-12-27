"""Common response and utility schemas.

Reusable schemas shared across multiple endpoints, including the mandatory
``ApiResponse[T]`` envelope for single-object/action endpoints and
``PaginatedApiResponse[T]`` envelope for list endpoints.
"""

from __future__ import annotations

import math
from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ErrorDetail(BaseModel):
    """Structured error payload inside ``ApiResponse`` / ``PaginatedApiResponse``."""

    code: str = Field(description="Machine-readable error code (e.g. PORTFOLIO_NOT_FOUND)")
    message: str = Field(description="Human-readable error description")


class PaginationMeta(BaseModel):
    """Pagination metadata returned under ``meta`` on every list API response."""

    total: int = Field(ge=0, description="Total number of records matching the query")
    page: int = Field(ge=1, description="Current 1-indexed page number")
    limit: int = Field(ge=1, description="Maximum number of records per page")
    total_pages: int = Field(ge=0, description="Total number of pages")
    skip: int = Field(ge=0, description="Number of records skipped (offset)")
    has_next: bool = Field(description="True when a subsequent page exists")
    has_prev: bool = Field(description="True when a previous page exists")

    @classmethod
    def build(cls, *, total: int, skip: int = 0, limit: int | None = None) -> PaginationMeta:
        """Compute pagination metadata from ``total``, ``skip``, and ``limit``."""
        effective_limit = limit if (limit is not None and limit > 0) else max(total, 1)
        total_pages = math.ceil(total / effective_limit) if total > 0 else 0
        page = (skip // effective_limit) + 1
        has_next = (skip + effective_limit) < total
        has_prev = skip > 0
        return cls(
            total=total,
            page=page,
            limit=effective_limit,
            total_pages=total_pages,
            skip=skip,
            has_next=has_next,
            has_prev=has_prev,
        )


class ApiResponse(BaseModel, Generic[T]):
    """Standard response envelope returned by every non-list API endpoint and exception handler."""

    success: bool = Field(description="True for 2xx responses, False for errors")
    data: T | None = Field(default=None, description="Endpoint payload on success, null on error")
    message: str = Field(default="OK", description="Human-readable summary message")
    error: ErrorDetail | None = Field(default=None, description="Error details on failure, null on success")

    @classmethod
    def ok(cls, data: T | None = None, message: str = "OK") -> ApiResponse[T]:
        """Build a successful envelope."""
        return cls(success=True, data=data, message=message, error=None)

    @classmethod
    def fail(cls, code: str, message: str) -> ApiResponse[None]:
        """Build an error envelope."""
        return ApiResponse(success=False, data=None, message=message, error=ErrorDetail(code=code, message=message))


class PaginatedApiResponse(BaseModel, Generic[T]):
    """Standard paginated response envelope returned by every list API endpoint."""

    success: bool = Field(description="True for 2xx responses, False for errors")
    data: list[T] = Field(default_factory=list, description="Records for the current page")
    meta: PaginationMeta = Field(description="Pagination metadata (total, page, limit, total_pages, etc.)")
    message: str = Field(default="OK", description="Human-readable summary message")
    error: ErrorDetail | None = Field(default=None, description="Error details on failure, null on success")

    @classmethod
    def ok(
        cls,
        data: list[T],
        *,
        total: int,
        skip: int = 0,
        limit: int | None = None,
        message: str = "OK",
    ) -> PaginatedApiResponse[T]:
        """Build a successful paginated list envelope."""
        return cls(
            success=True,
            data=data,
            meta=PaginationMeta.build(total=total, skip=skip, limit=limit),
            message=message,
            error=None,
        )


class MessageResponse(BaseModel):
    """Generic message response.

    Attributes:
        message: Human-readable status or confirmation message.
    """

    message: str


class HealthResponse(BaseModel):
    """Health-check endpoint response.

    Attributes:
        status: Overall service status (e.g. ``"healthy"``).
        database: Database connectivity status.
        version: Application version string.
    """

    status: str
    database: str
    version: str


class PaginationParams(BaseModel):
    """Query parameters for paginated list endpoints.

    Attributes:
        skip: Number of records to skip (offset).
        limit: Maximum number of records to return per page.
    """

    skip: int = Field(default=0, ge=0, description="Number of records to skip")
    limit: int = Field(
        default=20,
        ge=1,
        le=100,
        description="Maximum records per page",
    )
