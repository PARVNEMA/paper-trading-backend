"""Unit tests for centralized FastAPI exception handlers."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from app.core.exceptions import register_exception_handlers


def _build_test_app() -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/integrity-error")
    async def raise_integrity_error() -> None:
        raise IntegrityError("INSERT INTO users ...", {}, Exception("UNIQUE constraint failed"))

    @app.get("/operational-error")
    async def raise_operational_error() -> None:
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    @app.get("/sqlalchemy-timeout")
    async def raise_sqlalchemy_timeout() -> None:
        raise SQLAlchemyTimeoutError("QueuePool limit reached")

    @app.get("/timeout")
    async def raise_timeout() -> None:
        raise TimeoutError("upstream timed out")

    @app.get("/sqlalchemy-error")
    async def raise_sqlalchemy_error() -> None:
        raise SQLAlchemyError("SELECT * FROM secret_table")

    @app.get("/unhandled")
    async def raise_unhandled() -> None:
        raise RuntimeError("boom")

    return app


@pytest.mark.asyncio
async def test_integrity_error_returns_409_envelope() -> None:
    app = _build_test_app()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/integrity-error")

    assert resp.status_code == 409
    body = resp.json()
    assert body["success"] is False
    assert body["data"] is None
    assert body["error"]["code"] == "CONFLICT"
    assert "UNIQUE constraint" not in body["error"]["message"]


@pytest.mark.asyncio
async def test_operational_error_returns_503_envelope() -> None:
    app = _build_test_app()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/operational-error")

    assert resp.status_code == 503
    body = resp.json()
    assert body["success"] is False
    assert body["data"] is None
    assert body["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert "connection refused" not in body["error"]["message"]


@pytest.mark.asyncio
async def test_sqlalchemy_timeout_returns_503_envelope() -> None:
    app = _build_test_app()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/sqlalchemy-timeout")

    assert resp.status_code == 503
    body = resp.json()
    assert body["success"] is False
    assert body["data"] is None
    assert body["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert "QueuePool" not in body["error"]["message"]


@pytest.mark.asyncio
async def test_builtin_timeout_returns_503_envelope() -> None:
    app = _build_test_app()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/timeout")

    assert resp.status_code == 503
    body = resp.json()
    assert body["success"] is False
    assert body["data"] is None
    assert body["error"]["code"] == "SERVICE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_sqlalchemy_error_returns_500_envelope_without_leaking_sql() -> None:
    app = _build_test_app()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/sqlalchemy-error")

    assert resp.status_code == 500
    body = resp.json()
    assert body["success"] is False
    assert body["data"] is None
    assert body["error"]["code"] == "DATABASE_ERROR"
    assert "secret_table" not in body["error"]["message"]


@pytest.mark.asyncio
async def test_unhandled_error_returns_500_envelope() -> None:
    app = _build_test_app()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/unhandled")

    assert resp.status_code == 500
    body = resp.json()
    assert body["success"] is False
    assert body["data"] is None
    assert body["error"]["code"] == "INTERNAL_SERVER_ERROR"
    assert "boom" not in body["error"]["message"]
