"""FastAPI application entry point.

Creates the FastAPI app instance, registers middleware, exception
handlers, and routers, and defines the application lifespan for
startup/shutdown events.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from scalar_fastapi import Theme, add_scalar_reference

from app.api.v1.api import api_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.langsmith import configure_langsmith
from app.core.logging import setup_logging
from app.core.scheduler import start_scheduler, stop_scheduler
from app.db.session import check_db_connection, connect_with_retry, dispose_engine
from app.middlewares.logging import RequestLoggingMiddleware
from app.schemas.common import ApiResponse, HealthResponse, MessageResponse

logger = logging.getLogger(__name__)
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Application lifespan managing startup and shutdown tasks."""
    # ── Startup ──────────────────────────────────────────────────────
    setup_logging()
    configure_langsmith(settings)
    logger.info(
        "Starting %s v%s [%s]",
        settings.APP_NAME,
        settings.APP_VERSION,
        settings.ENVIRONMENT,
    )

    # Verify database connectivity with retry.
    try:
        await connect_with_retry()
        logger.info("Database connection verified")
    except Exception:
        logger.warning("Could not verify database connection at startup")

    start_scheduler()

    yield

    # ── Shutdown ─────────────────────────────────────────────────────
    stop_scheduler()
    await dispose_engine()
    logger.info("Application shutdown complete")


def create_app() -> FastAPI:
    """Factory function that builds and configures the FastAPI app."""
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="A production-ready FastAPI boilerplate template.",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    add_scalar_reference(
        app,
        route="/scalar",
        theme=Theme.KEPLER,
        persist_auth=True,
        authentication={"preferredSecurityScheme": "BearerAuth"},
    )

    # Expose a simple HTTP Bearer scheme in OpenAPI so Scalar shows a plain
    # "Token" input box instead of the OAuth2 password form (our /login endpoint
    # wraps access_token inside ApiResponse.data).
    original_openapi = app.openapi

    def custom_openapi() -> dict[str, object]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = original_openapi()
        components = schema.setdefault("components", {})
        security_schemes = components.setdefault("securitySchemes", {})
        security_schemes["BearerAuth"] = {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
        }
        schema["security"] = [{"BearerAuth": []}]
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]

    # ── Middleware (order matters: outermost first) ───────────────────
    app.add_middleware(RequestLoggingMiddleware)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.add_middleware(GZipMiddleware, minimum_size=1000)

    if settings.ENVIRONMENT != "dev":
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=settings.TRUSTED_HOSTS,
        )

    # ── Exception handlers ───────────────────────────────────────────
    register_exception_handlers(app)

    # ── Routers ──────────────────────────────────────────────────────
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    # ── Health-check endpoints ───────────────────────────────────────
    @app.get("/", response_model=ApiResponse[MessageResponse], tags=["health"], summary="Root")
    async def root() -> ApiResponse[MessageResponse]:
        """Root endpoint — confirms the service is running."""
        msg = f"Welcome to {settings.APP_NAME}"
        return ApiResponse.ok(MessageResponse(message=msg), message=msg)

    @app.get("/health", response_model=ApiResponse[HealthResponse], tags=["health"], summary="Health check")
    async def health() -> ApiResponse[HealthResponse]:
        """Health-check endpoint that also pings the database."""
        db_ok = await check_db_connection()
        data = HealthResponse(
            status="healthy" if db_ok else "degraded",
            database="connected" if db_ok else "disconnected",
            version=settings.APP_VERSION,
        )
        return ApiResponse.ok(data, message=data.status)

    return app


# Create the app instance used by uvicorn.
app = create_app()

