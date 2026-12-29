"""Framework-agnostic business service for market data ingestion, validation, and status.

Note: NO ``fastapi`` imports are allowed in this module.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from app.core.clock import Clock, SystemClock
from app.core.config import get_settings
from app.core.market_calendar import is_trading_day
from app.domains.market_data.crud import calendar_crud, candle_crud, nifty50_quote_crud, stock_crud
from app.domains.market_data.indicators import (
    calculate_indicators,
    compute_period_returns,
    format_period_returns,
)
from app.domains.market_data.models import (
    DataStatus,
    MarketCalendarDay,
    Stock,
)
from app.domains.market_data.providers.base import MarketDataProvider
from app.domains.market_data.providers.yfinance_provider import YFinanceProvider
from app.domains.market_data.schemas import (
    BenchmarkSeriesResponse,
    IndicatorSnapshot,
    LiveCandleResponse,
    LiveStockPreviewResponse,
    MarketCandleResponse,
    MarketStatusResponse,
    MarketSyncResponse,
    Nifty50ListResponse,
    Nifty50StockItem,
    QuoteResponse,
    QuotesListResponse,
    SeedUniverseResponse,
)
from app.domains.market_data.universe import (
    BENCHMARK_SEED,
    CONTEXT_INDEX_SEED,
    NIFTY50_EFFECTIVE_FROM,
    NIFTY50_SEED,
    NSE_SEED_HOLIDAYS_2026,
    SeedStock,
    get_seed_stock,
)
from app.domains.market_data.validation import validate_candle_series
from app.domains.system_events.crud import system_event_crud
from app.domains.system_events.models import EventSeverity

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


def build_default_provider() -> YFinanceProvider:
    """Create a ``YFinanceProvider`` configured from application settings."""
    settings = get_settings()
    return YFinanceProvider(
        batch_size=settings.YFINANCE_BATCH_SIZE,
        max_retries=settings.YFINANCE_MAX_RETRIES,
        base_backoff_seconds=settings.YFINANCE_BASE_BACKOFF_SECONDS,
        circuit_breaker_threshold=settings.YFINANCE_CIRCUIT_BREAKER_THRESHOLD,
    )


class MarketDataService:
    """Orchestrates seeding, provider sync, OHLC validation, freshness, and indicators."""

    def __init__(
        self,
        provider: MarketDataProvider | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.provider: MarketDataProvider = provider or build_default_provider()
        self.clock: Clock = clock or SystemClock()

    async def seed_universe_and_calendar(
        self,
        db: AsyncSession,
        *,
        universe_version: str | None = None,
    ) -> SeedUniverseResponse:
        """Idempotently seed benchmark, context index, and NSE holidays (lean on-demand mode).

        Individual NIFTY 50 stocks are added automatically on demand via
        ``ensure_tracked_stock`` when traded, AI-selected, or explicitly synced.
        """
        settings = get_settings()
        version = universe_version or settings.DEFAULT_UNIVERSE_VERSION

        stocks_created = 0
        stocks_existing = 0
        constituents_created = 0

        core_seeds: tuple[SeedStock, ...] = (BENCHMARK_SEED, CONTEXT_INDEX_SEED)
        existing_stocks = await stock_crud.get_by_symbols(db, [seed.symbol for seed in core_seeds])
        for seed in core_seeds:
            symbol_upper = seed.symbol.upper()
            if symbol_upper not in existing_stocks:
                db.add(
                    Stock(
                        symbol=symbol_upper,
                        company_name=seed.company_name,
                        exchange="NSE",
                        sector=seed.sector,
                        aliases_json=list(seed.aliases),
                        is_active=True,
                        is_benchmark=seed.is_benchmark,
                        is_index=seed.is_index,
                        data_status=DataStatus.PENDING_DATA.value,
                    )
                )
                stocks_created += 1
            else:
                stocks_existing += 1

        holiday_dates = [holiday_date for holiday_date, _ in NSE_SEED_HOLIDAYS_2026]
        existing_dates = await calendar_crud.get_existing_dates(
            db,
            exchange="NSE",
            dates=holiday_dates,
        )
        calendar_days_created = 0
        for holiday_date, holiday_name in NSE_SEED_HOLIDAYS_2026:
            if holiday_date not in existing_dates:
                db.add(
                    MarketCalendarDay(
                        exchange="NSE",
                        trade_date=holiday_date,
                        is_trading_day=False,
                        holiday_name=holiday_name,
                        source="seed-2026",
                    )
                )
                calendar_days_created += 1

        await db.flush()
        return SeedUniverseResponse(
            universe_version=version,
            stocks_created=stocks_created,
            stocks_existing=stocks_existing,
            constituents_created=constituents_created,
            calendar_days_created=calendar_days_created,
        )

    async def ensure_tracked_stock(
        self,
        db: AsyncSession,
        symbol: str,
        *,
        lookback_days: int = 30,
    ) -> Stock:
        """Ensure ``symbol`` exists in ``stocks`` and has recent daily candles synced."""
        normalized = symbol.strip().upper()
        stock = await stock_crud.get_by_symbol(db, normalized)
        if stock is None:
            seed = get_seed_stock(normalized)
            stock = Stock(
                symbol=normalized,
                company_name=seed.company_name if seed is not None else normalized,
                exchange="NSE",
                sector=seed.sector if seed is not None else None,
                aliases_json=list(seed.aliases) if seed is not None else [],
                is_active=True,
                is_benchmark=seed.is_benchmark if seed is not None else False,
                is_index=seed.is_index if seed is not None else False,
                data_status=DataStatus.PENDING_DATA.value,
            )
            db.add(stock)
            await db.flush()

        existing_candles = await candle_crud.get_candles(db, symbol=normalized, limit=1)
        if not existing_candles or stock.data_status == DataStatus.PENDING_DATA.value:
            await self.sync_daily_candles(db, symbols=[normalized], lookback_days=lookback_days)
            refreshed = await stock_crud.get_by_symbol(db, normalized)
            if refreshed is not None:
                stock = refreshed
        return stock

    async def sync_daily_candles(
        self,
        db: AsyncSession,
        *,
        symbols: list[str] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        lookback_days: int = 30,
    ) -> MarketSyncResponse:
        """Fetch, validate, persist daily candles and update freshness / circuit-breaker state."""
        settings = get_settings()
        now_utc = self.clock.now_utc()
        effective_end = end_date or self.clock.today_ist()
        effective_start = start_date or (effective_end - timedelta(days=lookback_days))

        if symbols:
            target_symbols = sorted({s.strip().upper() for s in symbols if s.strip()})
        else:
            target_symbols = await stock_crud.get_all_active_symbols(db)
            for special in (settings.BENCHMARK_SYMBOL.upper(), settings.CONTEXT_INDEX_SYMBOL.upper()):
                if special not in target_symbols:
                    target_symbols.append(special)

        jump_threshold = Decimal(str(settings.PRICE_JUMP_ANOMALY_PCT))
        cb_threshold = settings.YFINANCE_CIRCUIT_BREAKER_THRESHOLD

        raw_history = await self.provider.get_daily_history(target_symbols, effective_start, effective_end)

        synced_symbols = 0
        failed_symbols: list[str] = []
        stale_symbols: list[str] = []
        candles_upserted = 0
        candles_rejected = 0
        anomalies_flagged = 0
        warnings: list[str] = []

        stocks_by_symbol = await stock_crud.get_by_symbols(db, target_symbols)
        if symbols:
            created_any = False
            for sym in target_symbols:
                if sym not in stocks_by_symbol:
                    seed = get_seed_stock(sym)
                    new_stock = Stock(
                        symbol=sym,
                        company_name=seed.company_name if seed is not None else sym,
                        exchange="NSE",
                        sector=seed.sector if seed is not None else None,
                        aliases_json=list(seed.aliases) if seed is not None else [],
                        is_active=True,
                        is_benchmark=seed.is_benchmark if seed is not None else False,
                        is_index=seed.is_index if seed is not None else False,
                        data_status=DataStatus.PENDING_DATA.value,
                    )
                    db.add(new_stock)
                    stocks_by_symbol[sym] = new_stock
                    created_any = True
            if created_any:
                await db.flush()
        existing_candles_by_key = await candle_crud.get_candles_map_for_range(
            db,
            provider=self.provider.provider_name,
            symbols=target_symbols,
            interval="1d",
            start_date=effective_start,
            end_date=effective_end,
        )

        for symbol in target_symbols:
            stock = stocks_by_symbol.get(symbol)
            candles = raw_history.get(symbol, [])

            if not candles:
                failed_symbols.append(symbol)
                if stock is not None:
                    _, tripped = await stock_crud.mark_sync_failure(
                        db,
                        stock,
                        circuit_breaker_threshold=cb_threshold,
                        flush=False,
                    )
                    if tripped:
                        stale_symbols.append(symbol)
                        await system_event_crud.record(
                            db,
                            event_type="MARKET_DATA_CIRCUIT_OPEN",
                            severity=EventSeverity.WARNING,
                            source="market_data",
                            symbol=symbol,
                            message=(
                                f"Circuit breaker tripped for {symbol} after "
                                f"{stock.consecutive_failures} consecutive failures; marked STALE."
                            ),
                            details_json={"provider": self.provider.provider_name},
                            occurred_at=now_utc,
                        )
                        warnings.append(f"{symbol}: marked STALE after {stock.consecutive_failures} failures")
                    else:
                        warnings.append(f"{symbol}: no candles returned by {self.provider.provider_name}")
                else:
                    warnings.append(f"{symbol}: no candles returned (symbol not registered in stocks table)")
                continue

            validation = validate_candle_series(candles, jump_anomaly_pct=jump_threshold)
            candles_rejected += len(validation.rejected_candles)
            anomalies_flagged += validation.anomaly_count

            for rejected in validation.rejected_candles:
                await system_event_crud.record(
                    db,
                    event_type="INVALID_CANDLE_REJECTED",
                    severity=EventSeverity.WARNING,
                    source="market_data",
                    symbol=symbol,
                    message=(
                        f"Rejected invalid candle for {symbol} on {rejected.candle.candle_date}: "
                        f"{rejected.rejection_reason}"
                    ),
                    occurred_at=now_utc,
                )

            if validation.anomaly_count > 0:
                warnings.append(f"{symbol}: {validation.anomaly_count} candle(s) flagged with >{jump_threshold}% jump")

            if not validation.valid_candles:
                failed_symbols.append(symbol)
                if stock is not None:
                    _, tripped = await stock_crud.mark_sync_failure(
                        db,
                        stock,
                        circuit_breaker_threshold=cb_threshold,
                        flush=False,
                    )
                    if tripped:
                        stale_symbols.append(symbol)
                continue

            upserted = await candle_crud.upsert_validated_candles(
                db,
                validated_candles=validation.valid_candles,
                fetched_at=now_utc,
                existing_by_key=existing_candles_by_key,
                flush=False,
            )
            candles_upserted += upserted
            synced_symbols += 1

            if stock is not None:
                await stock_crud.mark_sync_success(db, stock, synced_at=now_utc, flush=False)

        await db.flush()

        if failed_symbols:
            await system_event_crud.record(
                db,
                event_type="MARKET_SYNC_PARTIAL_FAILURE",
                severity=EventSeverity.WARNING,
                source="market_data",
                message=f"Sync completed with {len(failed_symbols)} failed symbol(s).",
                details_json={"failed_symbols": failed_symbols, "stale_symbols": stale_symbols},
                occurred_at=now_utc,
            )

        return MarketSyncResponse(
            provider=self.provider.provider_name,
            requested_symbols=len(target_symbols),
            synced_symbols=synced_symbols,
            failed_symbols=failed_symbols,
            stale_symbols=stale_symbols,
            candles_upserted=candles_upserted,
            candles_rejected=candles_rejected,
            anomalies_flagged=anomalies_flagged,
            warnings=warnings,
            completed_at=now_utc,
        )

    async def get_quotes(self, db: AsyncSession, symbols: list[str]) -> QuotesListResponse:
        """Fetch latest quotes from provider and attach local stock freshness status."""
        normalized = sorted({s.strip().upper() for s in symbols if s.strip()})
        raw_quotes = await self.provider.get_latest_quotes(normalized)
        items: list[QuoteResponse] = []
        warnings: list[str] = []

        for symbol in normalized:
            stock = await stock_crud.get_by_symbol(db, symbol)
            q = raw_quotes.get(symbol)
            if q is None or q.price is None:
                status = DataStatus.STALE if stock is not None else DataStatus.PENDING_DATA
                warnings.append(f"{symbol}: quote unavailable")
                items.append(
                    QuoteResponse(
                        symbol=symbol,
                        price=None,
                        previous_close=None,
                        change_pct=None,
                        volume=None,
                        as_of=None,
                        data_status=status,
                    )
                )
            else:
                items.append(
                    QuoteResponse(
                        symbol=symbol,
                        price=q.price,
                        previous_close=q.previous_close,
                        change_pct=q.change_pct,
                        volume=q.volume,
                        as_of=q.as_of,
                        data_status=DataStatus.FRESH,
                    )
                )

        return QuotesListResponse(items=items, warnings=warnings)

    async def get_nifty50_overview(
        self,
        db: AsyncSession,
        *,
        search: str | None = None,
        sector: str | None = None,
        include_prices: bool = True,
        refresh: bool = False,
    ) -> Nifty50ListResponse:
        """Return the NIFTY 50 catalog with DB-cached quotes (fetches on first call or ``refresh=True``)."""
        term = search.strip().lower() if search else None
        selected: list[SeedStock] = []
        for seed in NIFTY50_SEED:
            if sector and seed.sector != sector:
                continue
            if term:
                in_symbol = term in seed.symbol.lower()
                in_name = term in seed.company_name.lower()
                in_alias = any(term in alias.lower() for alias in seed.aliases)
                if not (in_symbol or in_name or in_alias):
                    continue
            selected.append(seed)
        selected.sort(key=lambda s: s.symbol)

        symbols = [seed.symbol.upper() for seed in selected]
        tracked_by_symbol = await stock_crud.get_by_symbols(db, symbols) if symbols else {}
        cached_quotes = await nifty50_quote_crud.get_all_map(db) if symbols else {}

        if include_prices and symbols:
            missing_symbols = [sym for sym in symbols if sym not in cached_quotes]
            to_fetch = symbols if refresh else missing_symbols
            if to_fetch:
                now_utc = self.clock.now_utc()
                raw_quotes = await self.provider.get_latest_quotes(to_fetch)
                seed_by_symbol = {seed.symbol.upper(): seed for seed in selected}
                upsert_rows: list[dict[str, object]] = []
                for sym in to_fetch:
                    seed = seed_by_symbol[sym]
                    quote = raw_quotes.get(sym)
                    has_price = quote is not None and quote.price is not None
                    upsert_rows.append(
                        {
                            "symbol": sym,
                            "company_name": seed.company_name,
                            "sector": seed.sector,
                            "price": quote.price if has_price and quote is not None else None,
                            "previous_close": quote.previous_close if has_price and quote is not None else None,
                            "change_pct": quote.change_pct if has_price and quote is not None else None,
                            "volume": quote.volume if has_price and quote is not None else None,
                            "as_of": quote.as_of if has_price and quote is not None else None,
                            "fetched_at": now_utc,
                            "data_status": (DataStatus.FRESH if has_price else DataStatus.PENDING_DATA).value,
                        }
                    )
                cached_quotes = await nifty50_quote_crud.upsert_many(
                    db,
                    rows=upsert_rows,
                    existing_map=cached_quotes,
                    flush=True,
                )

        items: list[Nifty50StockItem] = []
        warnings: list[str] = []
        for seed in selected:
            sym = seed.symbol.upper()
            tracked = tracked_by_symbol.get(sym)
            cached = cached_quotes.get(sym) if include_prices else None

            if include_prices and (cached is None or cached.price is None):
                warnings.append(f"{sym}: quote unavailable")
                status = DataStatus.STALE if tracked is not None else DataStatus.PENDING_DATA
                items.append(
                    Nifty50StockItem(
                        symbol=seed.symbol,
                        company_name=seed.company_name,
                        sector=seed.sector,
                        is_tracked=tracked is not None,
                        data_status=status,
                    )
                )
            elif cached is not None and cached.price is not None:
                items.append(
                    Nifty50StockItem(
                        symbol=seed.symbol,
                        company_name=seed.company_name,
                        sector=seed.sector,
                        price=cached.price,
                        previous_close=cached.previous_close,
                        change_pct=cached.change_pct,
                        volume=cached.volume,
                        as_of=cached.as_of,
                        is_tracked=tracked is not None,
                        data_status=DataStatus.FRESH,
                    )
                )
            else:
                status = DataStatus(tracked.data_status) if tracked is not None else DataStatus.PENDING_DATA
                items.append(
                    Nifty50StockItem(
                        symbol=seed.symbol,
                        company_name=seed.company_name,
                        sector=seed.sector,
                        is_tracked=tracked is not None,
                        data_status=status,
                    )
                )

        return Nifty50ListResponse(
            effective_from=NIFTY50_EFFECTIVE_FROM,
            items=items,
            total=len(items),
            warnings=warnings,
        )

    async def get_live_stock_preview(
        self,
        symbol: str,
        *,
        days: int = 30,
    ) -> LiveStockPreviewResponse:
        """Fetch live candles and compute indicators in memory without writing to the database.

        Intended for live scouting (e.g., AI pre-screening or mobile previews), NOT historical replays.
        """
        normalized = symbol.strip().upper()
        now_utc = self.clock.now_utc()
        effective_end = self.clock.today_ist()
        effective_start = effective_end - timedelta(days=days)
        seed = get_seed_stock(normalized)

        weekly_candles = []
        if hasattr(self.provider, "get_history"):
            weekly_start = effective_end - timedelta(days=400)
            daily_start = effective_end - timedelta(days=10)
            weekly_map, daily_map = await asyncio.gather(
                self.provider.get_history([normalized], weekly_start, effective_end, interval="1wk"),
                self.provider.get_history([normalized], daily_start, effective_end, interval="1d"),
            )
            weekly_candles = weekly_map.get(normalized, [])
            candles = daily_map.get(normalized, [])
        else:
            raw = await self.provider.get_daily_history([normalized], effective_start, effective_end)
            candles = raw.get(normalized, [])

        if not candles and not weekly_candles:
            return LiveStockPreviewResponse(
                symbol=normalized,
                company_name=seed.company_name if seed is not None else None,
                sector=seed.sector if seed is not None else None,
                provider=self.provider.provider_name,
                days=days,
                warnings=[f"{normalized}: no live candle data returned by provider"],
                fetched_at=now_utc,
            )

        as_of_date, latest_close, period_returns = compute_period_returns(
            daily_candles=candles,
            weekly_candles=weekly_candles,
        )
        period_returns_summary = format_period_returns(period_returns)

        latest = candles[-1] if candles else weekly_candles[-1]
        prev = candles[-2] if len(candles) >= 2 else None
        change_pct: Decimal | None = None
        if prev is not None and prev.close_price > 0:
            change_pct = (((latest.close_price - prev.close_price) / prev.close_price) * Decimal("100")).quantize(
                Decimal("0.01")
            )

        if hasattr(self.provider, "get_history"):
            return LiveStockPreviewResponse(
                symbol=normalized,
                company_name=seed.company_name if seed is not None else None,
                sector=seed.sector if seed is not None else None,
                provider=self.provider.provider_name,
                days=days,
                latest_price=latest.close_price,
                previous_close=prev.close_price if prev is not None else None,
                change_pct=change_pct,
                period_returns=period_returns,
                period_returns_summary=period_returns_summary,
                candles=[
                    LiveCandleResponse(
                        candle_date=c.candle_date,
                        open_price=c.open_price,
                        high_price=c.high_price,
                        low_price=c.low_price,
                        close_price=c.close_price,
                        adj_close=c.adj_close,
                        volume=c.volume,
                    )
                    for c in candles
                ],
                indicators=None,
                warnings=[],
                fetched_at=now_utc,
            )

        indicators = calculate_indicators(normalized, candles)
        if indicators.as_of_date is None:
            indicators.as_of_date = as_of_date
        if indicators.close_price is None:
            indicators.close_price = latest_close
        return LiveStockPreviewResponse(
            symbol=normalized,
            company_name=seed.company_name if seed is not None else None,
            sector=seed.sector if seed is not None else None,
            provider=self.provider.provider_name,
            days=days,
            latest_price=latest.close_price,
            previous_close=prev.close_price if prev is not None else None,
            change_pct=change_pct,
            period_returns=period_returns,
            period_returns_summary=period_returns_summary,
            candles=[
                LiveCandleResponse(
                    candle_date=c.candle_date,
                    open_price=c.open_price,
                    high_price=c.high_price,
                    low_price=c.low_price,
                    close_price=c.close_price,
                    adj_close=c.adj_close,
                    volume=c.volume,
                )
                for c in candles
            ],
            indicators=indicators,
            warnings=list(indicators.warnings),
            fetched_at=now_utc,
        )

    async def get_status(self, db: AsyncSession) -> MarketStatusResponse:
        """Compute aggregate market data freshness and operational status."""
        settings = get_settings()
        stocks = await stock_crud.get_all(db)
        holidays = await calendar_crud.get_holidays(db, exchange="NSE")
        today_ist = self.clock.today_ist()
        trading_today = is_trading_day(today_ist, holidays=holidays)

        fresh = sum(1 for s in stocks if s.data_status == DataStatus.FRESH.value)
        stale_symbols = [s.symbol for s in stocks if s.data_status == DataStatus.STALE.value]
        pending = sum(1 for s in stocks if s.data_status == DataStatus.PENDING_DATA.value)
        errors = sum(1 for s in stocks if s.data_status == DataStatus.ERROR.value)

        synced_times = [s.last_synced_at for s in stocks if s.last_synced_at is not None]
        last_synced_at = max(synced_times) if synced_times else None
        latest_candle_date = await candle_crud.get_latest_candle_date(db)

        warnings: list[str] = []
        if not stocks:
            overall = DataStatus.PENDING_DATA
            warnings.append("Universe not seeded yet. Call POST /api/v1/market/seed-universe.")
        elif stale_symbols:
            overall = DataStatus.STALE
            warnings.append(f"{len(stale_symbols)} symbol(s) marked STALE.")
        elif errors > 0:
            overall = DataStatus.ERROR
            warnings.append(f"{errors} symbol(s) experienced sync errors.")
        elif fresh == 0:
            overall = DataStatus.PENDING_DATA
            warnings.append("No candles synced yet. Call POST /api/v1/market/sync.")
        else:
            overall = DataStatus.FRESH

        return MarketStatusResponse(
            overall_status=overall,
            provider=self.provider.provider_name,
            total_stocks=len(stocks),
            fresh_stocks=fresh,
            stale_stocks=len(stale_symbols),
            pending_stocks=pending,
            error_stocks=errors,
            stale_symbols=stale_symbols,
            last_synced_at=last_synced_at,
            latest_candle_date=latest_candle_date,
            benchmark_symbol=settings.BENCHMARK_SYMBOL,
            context_index_symbol=settings.CONTEXT_INDEX_SYMBOL,
            is_trading_day_today=trading_today,
            warnings=warnings,
        )

    async def get_benchmark_series(
        self,
        db: AsyncSession,
        *,
        limit: int = 120,
    ) -> BenchmarkSeriesResponse:
        """Return ``NIFTYBEES.NS`` benchmark and ``^NSEI`` index candles + indicators."""
        settings = get_settings()
        bench_sym = settings.BENCHMARK_SYMBOL.upper()
        ctx_sym = settings.CONTEXT_INDEX_SYMBOL.upper()

        bench_candles = await candle_crud.get_candles(db, symbol=bench_sym, limit=limit)
        ctx_candles = await candle_crud.get_candles(db, symbol=ctx_sym, limit=limit)

        bench_ind: IndicatorSnapshot | None = calculate_indicators(bench_sym, bench_candles) if bench_candles else None
        ctx_ind: IndicatorSnapshot | None = calculate_indicators(ctx_sym, ctx_candles) if ctx_candles else None

        return BenchmarkSeriesResponse(
            benchmark_symbol=bench_sym,
            context_index_symbol=ctx_sym,
            benchmark_candles=[MarketCandleResponse.model_validate(c) for c in bench_candles],
            benchmark_indicators=bench_ind,
            context_candles=[MarketCandleResponse.model_validate(c) for c in ctx_candles],
            context_indicators=ctx_ind,
        )
