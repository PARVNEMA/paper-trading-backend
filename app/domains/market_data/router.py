"""Thin FastAPI router for market data endpoints."""

from __future__ import annotations

import hmac
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException, UnauthorizedException
from app.db.session import get_db
from app.dependencies.auth import get_current_active_user
from app.domains.market_data.controller import market_data_controller
from app.domains.market_data.schemas import (
    BenchmarkSeriesResponse,
    IndicatorSnapshot,
    LiveStockPreviewResponse,
    MarketCalendarDayResponse,
    MarketCandleListResponse,
    MarketCronSyncResponse,
    MarketStatusResponse,
    MarketSyncRequest,
    MarketSyncResponse,
    Nifty50ListResponse,
    QuotesListResponse,
    SeedUniverseResponse,
    StockResponse,
)
from app.models.user import User
from app.schemas.common import ApiResponse, PaginatedApiResponse

router = APIRouter()

DbSessionDep = Annotated[AsyncSession, Depends(get_db)]
ActiveUserDep = Annotated[User, Depends(get_current_active_user)]


@router.get(
    "/stocks",
    response_model=PaginatedApiResponse[StockResponse],
    status_code=status.HTTP_200_OK,
    summary="List tracked stocks, benchmark ETF, and index",
)
async def list_stocks(
    db: DbSessionDep,
    search: str | None = None,
    sector: str | None = None,
    is_active: bool | None = None,
    universe_version: str | None = None,
    include_non_equity: bool = True,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> PaginatedApiResponse[StockResponse]:
    """List stocks with search, sector, active, and universe filters."""
    items, total = await market_data_controller.list_stocks(
        db,
        search=search,
        sector=sector,
        is_active=is_active,
        universe_version=universe_version,
        include_non_equity=include_non_equity,
        skip=skip,
        limit=limit,
    )
    return PaginatedApiResponse.ok(items, total=total, skip=skip, limit=limit)


@router.get(
    "/stocks/{symbol}",
    response_model=ApiResponse[StockResponse],
    status_code=status.HTTP_200_OK,
    summary="Get stock detail and freshness status",
)
async def get_stock(symbol: str, db: DbSessionDep) -> ApiResponse[StockResponse]:
    """Fetch metadata and data-health state for a symbol."""
    data = await market_data_controller.get_stock(db, symbol=symbol)
    return ApiResponse.ok(data)


@router.get(
    "/stocks/{symbol}/candles",
    response_model=ApiResponse[MarketCandleListResponse],
    status_code=status.HTTP_200_OK,
    summary="Get daily OHLCV candles for a symbol",
)
async def get_candles(
    symbol: str,
    db: DbSessionDep,
    interval: str = "1d",
    start_date: date | None = None,
    end_date: date | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 365,
) -> ApiResponse[MarketCandleListResponse]:
    """Fetch validated daily candles for a symbol."""
    data = await market_data_controller.get_candles(
        db,
        symbol=symbol,
        interval=interval,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
    )
    return ApiResponse.ok(data)


@router.get(
    "/stocks/{symbol}/indicators",
    response_model=ApiResponse[IndicatorSnapshot],
    status_code=status.HTTP_200_OK,
    summary="Get deterministic indicators for a symbol",
)
async def get_indicators(
    symbol: str,
    db: DbSessionDep,
    limit: Annotated[int, Query(ge=1, le=1000)] = 300,
) -> ApiResponse[IndicatorSnapshot]:
    """Compute EMA20/50, RSI14, ATR14, volume ratio, returns, and 52w range."""
    data = await market_data_controller.get_indicators(db, symbol=symbol, limit=limit)
    return ApiResponse.ok(data)


@router.get(
    "/stocks/{symbol}/live",
    response_model=ApiResponse[LiveStockPreviewResponse],
    status_code=status.HTTP_200_OK,
    summary="Fetch live candles and indicators directly from provider (no DB writes)",
)
async def get_live_stock_preview(
    symbol: str,
    days: Annotated[int, Query(ge=5, le=365)] = 30,
) -> ApiResponse[LiveStockPreviewResponse]:
    """Read-only live scouting endpoint for AI pre-screening or untracked mobile previews."""
    data = await market_data_controller.get_live_stock_preview(symbol=symbol, days=days)
    return ApiResponse.ok(data)


@router.get(
    "/quotes",
    response_model=ApiResponse[QuotesListResponse],
    status_code=status.HTTP_200_OK,
    summary="Get latest quotes for comma-separated symbols",
)
async def get_quotes(
    db: DbSessionDep,
    symbols: Annotated[str, Query(min_length=1, description="Comma-separated symbols, e.g. TCS.NS,INFY.NS")],
) -> ApiResponse[QuotesListResponse]:
    """Fetch latest quote snapshots via the configured market data provider."""
    symbol_list = [s.strip() for s in symbols.split(",") if s.strip()]
    data = await market_data_controller.get_quotes(db, symbols=symbol_list)
    return ApiResponse.ok(data)


@router.get(
    "/nifty50",
    response_model=ApiResponse[Nifty50ListResponse],
    status_code=status.HTTP_200_OK,
    summary="List NIFTY 50 stocks with names and DB-cached current prices",
)
async def get_nifty50(
    db: DbSessionDep,
    search: str | None = None,
    sector: str | None = None,
    include_prices: bool = True,
    refresh: bool = False,
) -> ApiResponse[Nifty50ListResponse]:
    """Return the NIFTY 50 list from DB cache; fetches and stores prices on first call or ``refresh=true``."""
    data = await market_data_controller.get_nifty50(
        db,
        search=search,
        sector=sector,
        include_prices=include_prices,
        refresh=refresh,
    )
    return ApiResponse.ok(data)


@router.get(
    "/benchmark",
    response_model=ApiResponse[BenchmarkSeriesResponse],
    status_code=status.HTTP_200_OK,
    summary="Get NIFTYBEES.NS benchmark and ^NSEI index series",
)
async def get_benchmark(
    db: DbSessionDep,
    limit: Annotated[int, Query(ge=1, le=1000)] = 120,
) -> ApiResponse[BenchmarkSeriesResponse]:
    """Fetch benchmark ETF and index context candles with indicators."""
    data = await market_data_controller.get_benchmark(db, limit=limit)
    return ApiResponse.ok(data)


@router.get(
    "/status",
    response_model=ApiResponse[MarketStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Get market data freshness and health status",
)
async def get_status(db: DbSessionDep) -> ApiResponse[MarketStatusResponse]:
    """Return overall freshness status, stale symbols, and latest sync timestamps."""
    data = await market_data_controller.get_status(db)
    return ApiResponse.ok(data)


@router.get(
    "/calendar",
    response_model=PaginatedApiResponse[MarketCalendarDayResponse],
    status_code=status.HTTP_200_OK,
    summary="List NSE market calendar entries",
)
async def get_calendar(
    db: DbSessionDep,
    start_date: date | None = None,
    end_date: date | None = None,
    holidays_only: bool = False,
) -> PaginatedApiResponse[MarketCalendarDayResponse]:
    """List NSE trading calendar / holiday records."""
    items, total = await market_data_controller.get_calendar(
        db,
        start_date=start_date,
        end_date=end_date,
        holidays_only=holidays_only,
    )
    return PaginatedApiResponse.ok(items, total=total)


@router.post(
    "/seed-universe",
    response_model=ApiResponse[SeedUniverseResponse],
    status_code=status.HTTP_200_OK,
    summary="Seed NIFTY 50 stocks, benchmark, index, and NSE holiday calendar",
)
async def seed_universe(
    db: DbSessionDep,
    _current_user: ActiveUserDep,
    universe_version: str | None = None,
) -> ApiResponse[SeedUniverseResponse]:
    """Idempotently populate the NIFTY 50 universe and 2026 NSE holidays."""
    data = await market_data_controller.seed_universe(db, universe_version=universe_version)
    return ApiResponse.ok(data, message="Universe seeded")


def verify_cron_secret(authorization: Annotated[str | None, Header()] = None) -> None:
    """Validate ``Authorization: Bearer <CRON_SECRET>`` for scheduled cron triggers."""
    secret = get_settings().CRON_SECRET.strip()
    if not secret:
        raise AppException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="CRON_SECRET is not configured",
            error_code="CRON_SECRET_NOT_CONFIGURED",
        )
    if not authorization or not authorization.startswith("Bearer "):
        raise UnauthorizedException(detail="Missing cron bearer token", error_code="INVALID_CRON_SECRET")
    provided = authorization[len("Bearer ") :].strip()
    if not hmac.compare_digest(provided, secret):
        raise UnauthorizedException(detail="Invalid cron bearer token", error_code="INVALID_CRON_SECRET")


@router.post(
    "/sync",
    response_model=ApiResponse[MarketSyncResponse],
    status_code=status.HTTP_200_OK,
    summary="Fetch, validate, and persist daily OHLCV candles",
)
async def sync_market_data(
    payload: MarketSyncRequest,
    db: DbSessionDep,
    _current_user: ActiveUserDep,
) -> ApiResponse[MarketSyncResponse]:
    """Trigger a market data sync via the configured provider."""
    data = await market_data_controller.sync_market_data(db, payload=payload)
    return ApiResponse.ok(data, message="Market data synced")


@router.get(
    "/cron/sync",
    response_model=ApiResponse[MarketCronSyncResponse],
    status_code=status.HTTP_200_OK,
    summary="Scheduled cron endpoint to refresh NIFTY 50 quotes and tracked stock candles",
)
async def cron_sync_market_data(
    db: DbSessionDep,
    _cron_auth: Annotated[None, Depends(verify_cron_secret)],
    slot: Annotated[str, Query(max_length=32)] = "scheduled",
    lookback_days: Annotated[int, Query(ge=1, le=365)] = 10,
) -> ApiResponse[MarketCronSyncResponse]:
    """Refresh all NIFTY 50 cached quotes and sync daily candles for all tracked stocks."""
    data = await market_data_controller.run_scheduled_sync(
        db,
        slot=slot,
        lookback_days=lookback_days,
    )
    return ApiResponse.ok(data, message=f"Scheduled market sync ({slot}) completed")
