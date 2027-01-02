"""Controller orchestrating market_data operations and DB transaction boundaries."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.market_data.crud import calendar_crud, candle_crud, stock_crud
from app.domains.market_data.exceptions import StockNotFoundException
from app.domains.market_data.indicators import calculate_indicators
from app.domains.market_data.models import DataStatus
from app.domains.market_data.schemas import (
    BenchmarkSeriesResponse,
    IndicatorSnapshot,
    LiveStockPreviewResponse,
    MarketCalendarDayResponse,
    MarketCandleListResponse,
    MarketCandleResponse,
    MarketCronSyncResponse,
    MarketStatusResponse,
    MarketSyncRequest,
    MarketSyncResponse,
    Nifty50ListResponse,
    QuotesListResponse,
    SeedUniverseResponse,
    StockResponse,
)
from app.domains.market_data.service import MarketDataService
from app.domains.market_data.universe import search_seed_stocks

if TYPE_CHECKING:
    from datetime import date

    from sqlalchemy.ext.asyncio import AsyncSession


class MarketDataController:
    """Thin orchestration layer between FastAPI router and ``MarketDataService``."""

    def __init__(self, service: MarketDataService | None = None) -> None:
        self.service = service or MarketDataService()

    async def list_stocks(
        self,
        db: AsyncSession,
        *,
        search: str | None = None,
        sector: str | None = None,
        is_active: bool | None = None,
        universe_version: str | None = None,
        include_non_equity: bool = True,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[StockResponse], int]:
        """List tracked DB stocks; on ``search``, also include untracked catalog/live previews."""
        items, total = await stock_crud.list_filtered(
            db,
            search=search,
            sector=sector,
            is_active=is_active,
            universe_version=universe_version,
            include_non_equity=include_non_equity,
            skip=skip,
            limit=limit,
        )
        responses = [StockResponse.model_validate(item) for item in items]

        if search and search.strip():
            seen = {r.symbol.upper() for r in responses}
            catalog_matches = search_seed_stocks(
                search=search,
                sector=sector,
                include_non_equity=include_non_equity,
            )
            untracked: list[StockResponse] = []
            for seed in catalog_matches:
                if seed.symbol.upper() in seen:
                    continue
                untracked.append(
                    StockResponse(
                        id=None,
                        symbol=seed.symbol,
                        company_name=seed.company_name,
                        exchange="NSE",
                        sector=seed.sector,
                        industry=None,
                        aliases_json=list(seed.aliases),
                        is_active=True,
                        is_benchmark=seed.is_benchmark,
                        is_index=seed.is_index,
                        data_status=DataStatus.PENDING_DATA,
                        consecutive_failures=0,
                        last_synced_at=None,
                        created_at=None,
                        updated_at=None,
                        is_tracked=False,
                    )
                )
            if untracked:
                combined = responses + untracked
                return combined[:limit], total + len(untracked)

        return responses, total

    async def get_stock(self, db: AsyncSession, *, symbol: str) -> StockResponse:
        """Return stock metadata and freshness status."""
        stock = await stock_crud.get_by_symbol(db, symbol)
        if stock is None:
            raise StockNotFoundException(symbol.upper())
        return StockResponse.model_validate(stock)

    async def get_candles(
        self,
        db: AsyncSession,
        *,
        symbol: str,
        interval: str = "1d",
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 365,
    ) -> MarketCandleListResponse:
        """Return persisted valid candles for ``symbol``."""
        normalized = symbol.upper()
        stock = await stock_crud.get_by_symbol(db, normalized)
        if stock is None:
            raise StockNotFoundException(normalized)
        rows = await candle_crud.get_candles(
            db,
            symbol=normalized,
            interval=interval,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )
        return MarketCandleListResponse(
            symbol=normalized,
            interval=interval,
            items=[MarketCandleResponse.model_validate(r) for r in rows],
            total=len(rows),
        )

    async def get_indicators(
        self,
        db: AsyncSession,
        *,
        symbol: str,
        limit: int = 300,
    ) -> IndicatorSnapshot:
        """Compute deterministic indicators from persisted candles for ``symbol``."""
        normalized = symbol.upper()
        stock = await stock_crud.get_by_symbol(db, normalized)
        if stock is None:
            raise StockNotFoundException(normalized)
        rows = await candle_crud.get_candles(db, symbol=normalized, limit=limit)
        return calculate_indicators(normalized, rows)

    async def get_quotes(self, db: AsyncSession, *, symbols: list[str]) -> QuotesListResponse:
        """Return latest quotes from provider."""
        return await self.service.get_quotes(db, symbols=symbols)

    async def get_nifty50(
        self,
        db: AsyncSession,
        *,
        search: str | None = None,
        sector: str | None = None,
        include_prices: bool = True,
        refresh: bool = False,
    ) -> Nifty50ListResponse:
        """Return the NIFTY 50 constituent list backed by DB-cached quotes."""
        result = await self.service.get_nifty50_overview(
            db,
            search=search,
            sector=sector,
            include_prices=include_prices,
            refresh=refresh,
        )
        if include_prices:
            await db.commit()
        return result

    async def get_live_stock_preview(
        self,
        *,
        symbol: str,
        days: int = 30,
    ) -> LiveStockPreviewResponse:
        """Return live candles and indicators directly from provider with zero DB writes."""
        return await self.service.get_live_stock_preview(symbol, days=days)

    async def get_benchmark(self, db: AsyncSession, *, limit: int = 120) -> BenchmarkSeriesResponse:
        """Return benchmark ETF and market index candles + indicators."""
        return await self.service.get_benchmark_series(db, limit=limit)

    async def get_status(self, db: AsyncSession) -> MarketStatusResponse:
        """Return overall freshness and health status."""
        return await self.service.get_status(db)

    async def get_calendar(
        self,
        db: AsyncSession,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        holidays_only: bool = False,
    ) -> tuple[list[MarketCalendarDayResponse], int]:
        """List NSE market calendar rows."""
        rows = await calendar_crud.list_days(
            db,
            exchange="NSE",
            start_date=start_date,
            end_date=end_date,
            holidays_only=holidays_only,
        )
        return [MarketCalendarDayResponse.model_validate(r) for r in rows], len(rows)

    async def seed_universe(
        self,
        db: AsyncSession,
        *,
        universe_version: str | None = None,
    ) -> SeedUniverseResponse:
        """Seed NIFTY 50 stocks, constituents, benchmark, index, and holidays atomically."""
        result = await self.service.seed_universe_and_calendar(db, universe_version=universe_version)
        await db.commit()
        return result

    async def sync_market_data(
        self,
        db: AsyncSession,
        *,
        payload: MarketSyncRequest,
    ) -> MarketSyncResponse:
        """Sync daily candles and commit all candle/stock/event writes atomically."""
        result = await self.service.sync_daily_candles(
            db,
            symbols=payload.symbols,
            start_date=payload.start_date,
            end_date=payload.end_date,
            lookback_days=payload.lookback_days,
        )
        await db.commit()
        return result

    async def run_scheduled_sync(
        self,
        db: AsyncSession,
        *,
        slot: str = "scheduled",
        lookback_days: int = 10,
    ) -> MarketCronSyncResponse:
        """Refresh NIFTY 50 cached quotes and sync daily candles for all tracked stocks."""
        nifty50 = await self.service.get_nifty50_overview(
            db,
            include_prices=True,
            refresh=True,
        )
        candles_sync = await self.service.sync_daily_candles(
            db,
            lookback_days=lookback_days,
        )
        await db.commit()
        return MarketCronSyncResponse(
            slot=slot,
            nifty50_total=nifty50.total,
            nifty50_refreshed=sum(1 for item in nifty50.items if item.price is not None),
            nifty50_warnings=list(nifty50.warnings),
            candles_sync=candles_sync,
        )


market_data_controller = MarketDataController()
