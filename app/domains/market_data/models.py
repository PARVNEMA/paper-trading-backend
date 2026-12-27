"""SQLAlchemy ORM models for the market_data domain.

Covers:
- ``Stock`` — NSE symbols, metadata, aliases, and freshness/circuit-breaker state
- ``MarketCalendarDay`` — NSE trading calendar and holiday overrides
- ``UniverseConstituent`` — dated NIFTY 50 constituent snapshots
- ``MarketCandle`` — persisted daily OHLCV candles with validation/anomaly flags
- ``MarketSnapshot`` — frozen point-in-time snapshot records linked to competitions
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class DataStatus(StrEnum):
    """Freshness / health status for market data."""

    FRESH = "FRESH"
    STALE = "STALE"
    PENDING_DATA = "PENDING_DATA"
    ERROR = "ERROR"


class Stock(TimestampMixin, Base):
    """Trackable equity, benchmark ETF, or market context index."""

    __tablename__ = "stocks"

    symbol: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)
    company_name: Mapped[str] = mapped_column(String(160), nullable=False)
    exchange: Mapped[str] = mapped_column(String(16), nullable=False, default="NSE")
    sector: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    industry: Mapped[str | None] = mapped_column(String(120), nullable=True)
    aliases_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    is_benchmark: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_index: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    data_status: Mapped[str] = mapped_column(String(20), nullable=False, default=DataStatus.PENDING_DATA.value)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MarketCalendarDay(TimestampMixin, Base):
    """NSE market calendar entries for holiday and session-hour awareness."""

    __tablename__ = "market_calendar"
    __table_args__ = (UniqueConstraint("exchange", "trade_date", name="uq_market_calendar_exchange_date"),)

    exchange: Mapped[str] = mapped_column(String(16), nullable=False, default="NSE")
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    is_trading_day: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    holiday_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    session_open_ist: Mapped[time] = mapped_column(Time, nullable=False, default=time(9, 15))
    session_close_ist: Mapped[time] = mapped_column(Time, nullable=False, default=time(15, 30))
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="seed")


class UniverseConstituent(TimestampMixin, Base):
    """Dated universe constituent mapping (e.g., NIFTY 50 v1)."""

    __tablename__ = "universe_constituents"
    __table_args__ = (
        UniqueConstraint(
            "universe_version",
            "symbol",
            "effective_from",
            name="uq_universe_constituent_version_symbol_from",
        ),
        Index("ix_universe_constituents_version_symbol", "universe_version", "symbol"),
    )

    universe_version: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)


class MarketCandle(TimestampMixin, Base):
    """Persisted OHLCV candle with raw OHLC, adjusted close, and corporate actions."""

    __tablename__ = "market_candles"
    __table_args__ = (
        UniqueConstraint(
            "provider",
            "symbol",
            "interval",
            "candle_date",
            name="uq_market_candles_provider_symbol_interval_date",
        ),
        Index("ix_market_candles_symbol_date", "symbol", "candle_date"),
    )

    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="yfinance")
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    interval: Mapped[str] = mapped_column(String(16), nullable=False, default="1d")
    candle_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    open_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    high_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    low_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    close_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    adj_close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    volume: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    dividends: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0"))
    stock_splits: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False, default=Decimal("0"))
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    has_anomaly: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    anomaly_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class MarketSnapshot(TimestampMixin, Base):
    """Frozen point-in-time market snapshot used for fair Human vs AI decisions."""

    __tablename__ = "market_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "competition_id",
            "trade_date",
            "cutoff_utc",
            name="uq_market_snapshots_competition_date_cutoff",
        ),
        Index("ix_market_snapshots_hash", "snapshot_hash"),
    )

    competition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("competitions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    cutoff_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    universe_version: Mapped[str] = mapped_column(String(40), nullable=False)
    data_status: Mapped[str] = mapped_column(String(20), nullable=False, default=DataStatus.FRESH.value)
    symbols_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    data_warnings_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)


class Nifty50Quote(TimestampMixin, Base):
    """Cached latest quote snapshot for each NIFTY 50 constituent (50 rows max)."""

    __tablename__ = "nifty50_quotes"

    symbol: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)
    company_name: Mapped[str] = mapped_column(String(160), nullable=False)
    sector: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    previous_close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    change_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    volume: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    data_status: Mapped[str] = mapped_column(String(20), nullable=False, default=DataStatus.PENDING_DATA.value)
