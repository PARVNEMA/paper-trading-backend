"""Async SQLAlchemy 2.0 repositories for market_data."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import String, cast, func, or_, select

from app.crud.base import CRUDBase
from app.domains.market_data.models import (
    DataStatus,
    MarketCalendarDay,
    MarketCandle,
    Nifty50Quote,
    Stock,
    UniverseConstituent,
)
from app.domains.market_data.schemas import StockCreate, StockUpdate

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.domains.market_data.validation import ValidatedCandle


class CRUDStock(CRUDBase[Stock, StockCreate, StockUpdate]):
    """Repository for ``Stock`` records."""

    async def get_by_symbol(self, db: AsyncSession, symbol: str) -> Stock | None:
        """Lookup a stock by its exact symbol (case-insensitive normalized to upper)."""
        stmt = select(Stock).where(Stock.symbol == symbol.upper())
        return (await db.execute(stmt)).scalars().first()

    async def get_by_symbols(self, db: AsyncSession, symbols: list[str]) -> dict[str, Stock]:
        """Batch-lookup stocks by symbols in a single query."""
        normalized = [s.upper() for s in symbols]
        if not normalized:
            return {}
        stmt = select(Stock).where(Stock.symbol.in_(normalized))
        rows = (await db.execute(stmt)).scalars().all()
        return {row.symbol: row for row in rows}

    async def list_filtered(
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
    ) -> tuple[list[Stock], int]:
        """List stocks with search, sector, active, and universe filters."""
        stmt = select(Stock)
        count_stmt = select(func.count()).select_from(Stock)

        if universe_version is not None:
            subq = select(UniverseConstituent.symbol).where(
                UniverseConstituent.universe_version == universe_version,
                UniverseConstituent.effective_to.is_(None),
            )
            stmt = stmt.where(Stock.symbol.in_(subq))
            count_stmt = count_stmt.where(Stock.symbol.in_(subq))

        if search:
            pattern = f"%{search.strip()}%"
            cond = or_(
                Stock.symbol.ilike(pattern),
                Stock.company_name.ilike(pattern),
                cast(Stock.aliases_json, String).ilike(pattern),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        if sector:
            stmt = stmt.where(Stock.sector == sector)
            count_stmt = count_stmt.where(Stock.sector == sector)

        if is_active is not None:
            stmt = stmt.where(Stock.is_active == is_active)
            count_stmt = count_stmt.where(Stock.is_active == is_active)

        if not include_non_equity:
            stmt = stmt.where(Stock.is_benchmark.is_(False), Stock.is_index.is_(False))
            count_stmt = count_stmt.where(Stock.is_benchmark.is_(False), Stock.is_index.is_(False))

        stmt = stmt.order_by(Stock.symbol.asc()).offset(skip).limit(limit)
        items = list((await db.execute(stmt)).scalars().all())
        total = (await db.execute(count_stmt)).scalar_one()
        return items, total

    async def get_all_active_symbols(self, db: AsyncSession) -> list[str]:
        """Return all active symbols (equities, benchmark ETF, and context index)."""
        stmt = select(Stock.symbol).where(Stock.is_active.is_(True)).order_by(Stock.symbol.asc())
        return list((await db.execute(stmt)).scalars().all())

    async def get_all(self, db: AsyncSession) -> list[Stock]:
        """Return all stocks ordered by symbol."""
        stmt = select(Stock).order_by(Stock.symbol.asc())
        return list((await db.execute(stmt)).scalars().all())

    async def mark_sync_success(
        self,
        db: AsyncSession,
        stock: Stock,
        *,
        synced_at: datetime,
        flush: bool = True,
    ) -> Stock:
        """Mark a stock fresh and reset consecutive failure count."""
        stock.data_status = DataStatus.FRESH.value
        stock.consecutive_failures = 0
        stock.last_synced_at = synced_at
        db.add(stock)
        if flush:
            await db.flush()
        return stock

    async def mark_sync_failure(
        self,
        db: AsyncSession,
        stock: Stock,
        *,
        circuit_breaker_threshold: int,
        flush: bool = True,
    ) -> tuple[Stock, bool]:
        """Increment failure counter and trip to ``STALE`` once threshold is hit.

        Returns ``(stock, circuit_tripped)``.
        """
        stock.consecutive_failures += 1
        tripped = False
        if stock.consecutive_failures >= circuit_breaker_threshold:
            stock.data_status = DataStatus.STALE.value
            tripped = True
        else:
            stock.data_status = DataStatus.ERROR.value
        db.add(stock)
        if flush:
            await db.flush()
        return stock, tripped


class CRUDMarketCandle:
    """Repository for persisting and querying daily OHLCV candles."""

    async def upsert_validated_candles(
        self,
        db: AsyncSession,
        *,
        validated_candles: list[ValidatedCandle],
        fetched_at: datetime | None = None,
        existing_by_key: dict[tuple[str, str, str, date], MarketCandle] | None = None,
        flush: bool = True,
    ) -> int:
        """Idempotently insert or update candles keyed by ``(provider, symbol, interval, candle_date)``.

        Works identically on PostgreSQL and SQLite (used by test suite).
        """
        if not validated_candles:
            return 0

        ts = fetched_at or datetime.now(UTC)
        if existing_by_key is None:
            symbol = validated_candles[0].candle.symbol
            provider = validated_candles[0].candle.provider
            interval = validated_candles[0].candle.interval
            dates = [vc.candle.candle_date for vc in validated_candles]

            existing_stmt = select(MarketCandle).where(
                MarketCandle.provider == provider,
                MarketCandle.symbol == symbol,
                MarketCandle.interval == interval,
                MarketCandle.candle_date.in_(dates),
            )
            existing_rows = list((await db.execute(existing_stmt)).scalars().all())
            lookup = {(r.provider, r.symbol, r.interval, r.candle_date): r for r in existing_rows}
        else:
            lookup = existing_by_key

        count = 0
        for vc in validated_candles:
            c = vc.candle
            key = (c.provider, c.symbol, c.interval, c.candle_date)
            row = lookup.get(key)
            if row is None:
                row = MarketCandle(
                    provider=c.provider,
                    symbol=c.symbol,
                    interval=c.interval,
                    candle_date=c.candle_date,
                    open_price=c.open_price,
                    high_price=c.high_price,
                    low_price=c.low_price,
                    close_price=c.close_price,
                    adj_close=c.adj_close,
                    volume=c.volume,
                    dividends=c.dividends,
                    stock_splits=c.stock_splits,
                    is_valid=vc.is_valid,
                    has_anomaly=vc.has_anomaly,
                    anomaly_reason=vc.anomaly_reason,
                    fetched_at=ts,
                )
                db.add(row)
                lookup[key] = row
            else:
                row.open_price = c.open_price
                row.high_price = c.high_price
                row.low_price = c.low_price
                row.close_price = c.close_price
                row.adj_close = c.adj_close
                row.volume = c.volume
                row.dividends = c.dividends
                row.stock_splits = c.stock_splits
                row.is_valid = vc.is_valid
                row.has_anomaly = vc.has_anomaly
                row.anomaly_reason = vc.anomaly_reason
                row.fetched_at = ts
                db.add(row)
            count += 1

        if flush:
            await db.flush()
        return count

    async def get_candles_map_for_range(
        self,
        db: AsyncSession,
        *,
        provider: str,
        symbols: list[str],
        interval: str,
        start_date: date,
        end_date: date,
    ) -> dict[tuple[str, str, str, date], MarketCandle]:
        """Batch-load existing candles for multiple symbols in one query."""
        normalized = [s.upper() for s in symbols]
        if not normalized:
            return {}
        stmt = select(MarketCandle).where(
            MarketCandle.provider == provider,
            MarketCandle.symbol.in_(normalized),
            MarketCandle.interval == interval,
            MarketCandle.candle_date >= start_date,
            MarketCandle.candle_date <= end_date,
        )
        rows = (await db.execute(stmt)).scalars().all()
        return {(r.provider, r.symbol, r.interval, r.candle_date): r for r in rows}

    async def get_candles(
        self,
        db: AsyncSession,
        *,
        symbol: str,
        interval: str = "1d",
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 365,
        valid_only: bool = True,
    ) -> list[MarketCandle]:
        """Fetch chronological candles for ``symbol`` (most recent ``limit`` rows)."""
        stmt = select(MarketCandle).where(
            MarketCandle.symbol == symbol.upper(),
            MarketCandle.interval == interval,
        )
        if valid_only:
            stmt = stmt.where(MarketCandle.is_valid.is_(True))
        if start_date is not None:
            stmt = stmt.where(MarketCandle.candle_date >= start_date)
        if end_date is not None:
            stmt = stmt.where(MarketCandle.candle_date <= end_date)

        stmt = stmt.order_by(MarketCandle.candle_date.desc()).limit(limit)
        rows = list((await db.execute(stmt)).scalars().all())
        rows.reverse()
        return rows

    async def get_latest_candle_date(self, db: AsyncSession, *, interval: str = "1d") -> date | None:
        """Return the latest ``candle_date`` across all persisted valid candles."""
        stmt = select(func.max(MarketCandle.candle_date)).where(
            MarketCandle.interval == interval,
            MarketCandle.is_valid.is_(True),
        )
        return (await db.execute(stmt)).scalar_one_or_none()


class CRUDMarketCalendar:
    """Repository for NSE market calendar entries."""

    async def get_holidays(self, db: AsyncSession, *, exchange: str = "NSE") -> set[date]:
        """Return set of holiday dates for ``exchange``."""
        stmt = select(MarketCalendarDay.trade_date).where(
            MarketCalendarDay.exchange == exchange,
            MarketCalendarDay.is_trading_day.is_(False),
        )
        return set((await db.execute(stmt)).scalars().all())

    async def list_days(
        self,
        db: AsyncSession,
        *,
        exchange: str = "NSE",
        start_date: date | None = None,
        end_date: date | None = None,
        holidays_only: bool = False,
    ) -> list[MarketCalendarDay]:
        """List calendar entries with optional filters."""
        stmt = select(MarketCalendarDay).where(MarketCalendarDay.exchange == exchange)
        if start_date is not None:
            stmt = stmt.where(MarketCalendarDay.trade_date >= start_date)
        if end_date is not None:
            stmt = stmt.where(MarketCalendarDay.trade_date <= end_date)
        if holidays_only:
            stmt = stmt.where(MarketCalendarDay.is_trading_day.is_(False))
        stmt = stmt.order_by(MarketCalendarDay.trade_date.asc())
        return list((await db.execute(stmt)).scalars().all())

    async def get_by_date(
        self,
        db: AsyncSession,
        *,
        exchange: str,
        trade_date: date,
    ) -> MarketCalendarDay | None:
        """Fetch a single calendar day entry."""
        stmt = select(MarketCalendarDay).where(
            MarketCalendarDay.exchange == exchange,
            MarketCalendarDay.trade_date == trade_date,
        )
        return (await db.execute(stmt)).scalars().first()

    async def get_existing_dates(
        self,
        db: AsyncSession,
        *,
        exchange: str,
        dates: list[date],
    ) -> set[date]:
        """Batch-fetch existing calendar dates in a single query."""
        if not dates:
            return set()
        stmt = select(MarketCalendarDay.trade_date).where(
            MarketCalendarDay.exchange == exchange,
            MarketCalendarDay.trade_date.in_(dates),
        )
        return set((await db.execute(stmt)).scalars().all())


class CRUDUniverseConstituent:
    """Repository for dated universe constituents."""

    async def get_entry(
        self,
        db: AsyncSession,
        *,
        universe_version: str,
        symbol: str,
        effective_from: date,
    ) -> UniverseConstituent | None:
        """Look up a specific constituent record."""
        stmt = select(UniverseConstituent).where(
            UniverseConstituent.universe_version == universe_version,
            UniverseConstituent.symbol == symbol.upper(),
            UniverseConstituent.effective_from == effective_from,
        )
        return (await db.execute(stmt)).scalars().first()

    async def get_existing_symbols(
        self,
        db: AsyncSession,
        *,
        universe_version: str,
        effective_from: date,
    ) -> set[str]:
        """Batch-fetch existing constituent symbols for a universe snapshot."""
        stmt = select(UniverseConstituent.symbol).where(
            UniverseConstituent.universe_version == universe_version,
            UniverseConstituent.effective_from == effective_from,
        )
        return set((await db.execute(stmt)).scalars().all())


class CRUDNifty50Quote:
    """Repository for DB-cached NIFTY 50 latest quotes."""

    async def get_all_map(self, db: AsyncSession) -> dict[str, Nifty50Quote]:
        """Return all cached NIFTY 50 quotes keyed by uppercase symbol."""
        rows = (await db.execute(select(Nifty50Quote))).scalars().all()
        return {row.symbol.upper(): row for row in rows}

    async def upsert_many(
        self,
        db: AsyncSession,
        *,
        rows: list[dict[str, object]],
        existing_map: dict[str, Nifty50Quote] | None = None,
        flush: bool = True,
    ) -> dict[str, Nifty50Quote]:
        """Bulk insert or update NIFTY 50 quote cache rows."""
        by_symbol = dict(existing_map) if existing_map is not None else await self.get_all_map(db)
        for data in rows:
            symbol = str(data["symbol"]).upper()
            existing = by_symbol.get(symbol)
            if existing is None:
                obj = Nifty50Quote(**data)
                db.add(obj)
                by_symbol[symbol] = obj
            else:
                for key, value in data.items():
                    if key != "symbol":
                        setattr(existing, key, value)
        if flush:
            await db.flush()
        return by_symbol


stock_crud = CRUDStock(Stock)
candle_crud = CRUDMarketCandle()
calendar_crud = CRUDMarketCalendar()
universe_crud = CRUDUniverseConstituent()
nifty50_quote_crud = CRUDNifty50Quote()
