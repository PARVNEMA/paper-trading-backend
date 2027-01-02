"""Pydantic v2 schemas for the market_data domain."""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domains.market_data.models import DataStatus


class StockBase(BaseModel):
    """Shared stock fields."""

    symbol: str = Field(..., min_length=1, max_length=32)
    company_name: str = Field(..., min_length=1, max_length=160)
    exchange: str = Field(default="NSE", max_length=16)
    sector: str | None = Field(default=None, max_length=80)
    industry: str | None = Field(default=None, max_length=120)
    aliases_json: list[str] = Field(default_factory=list)
    is_active: bool = True
    is_benchmark: bool = False
    is_index: bool = False


class StockCreate(StockBase):
    """Payload for creating a stock record."""


class StockUpdate(BaseModel):
    """Partial update payload for a stock record."""

    company_name: str | None = Field(default=None, min_length=1, max_length=160)
    sector: str | None = Field(default=None, max_length=80)
    industry: str | None = Field(default=None, max_length=120)
    aliases_json: list[str] | None = None
    is_active: bool | None = None
    data_status: DataStatus | None = None
    consecutive_failures: int | None = Field(default=None, ge=0)
    last_synced_at: datetime | None = None


class StockResponse(StockBase):
    """API response schema for a stock (tracked DB row or untracked catalog preview)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID | None = None
    data_status: DataStatus
    consecutive_failures: int = 0
    last_synced_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    is_tracked: bool = True


class MarketCandleResponse(BaseModel):
    """API response schema for a daily OHLCV candle."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    provider: str
    symbol: str
    interval: str
    candle_date: date
    open_price: Decimal
    high_price: Decimal
    low_price: Decimal
    close_price: Decimal
    adj_close: Decimal | None
    volume: int
    dividends: Decimal
    stock_splits: Decimal
    is_valid: bool
    has_anomaly: bool
    anomaly_reason: str | None
    fetched_at: datetime


class MarketCandleListResponse(BaseModel):
    """List of candles for a symbol."""

    symbol: str
    interval: str
    items: list[MarketCandleResponse]
    total: int


class PeriodReturn(BaseModel):
    """Absolute and percentage price change over a lookback horizon."""

    base_date: date
    base_close: Decimal
    change: Decimal
    change_pct: Decimal


class IndicatorSnapshot(BaseModel):
    """Deterministic technical indicators calculated from daily candles."""

    symbol: str
    as_of_date: date | None
    close_price: Decimal | None
    candles_count: int
    ema_20: Decimal | None = None
    ema_50: Decimal | None = None
    rsi_14: Decimal | None = None
    atr_14: Decimal | None = None
    volume_avg_20: Decimal | None = None
    volume_ratio: Decimal | None = None
    return_5d_pct: Decimal | None = None
    return_20d_pct: Decimal | None = None
    period_returns: dict[str, PeriodReturn | None] = Field(default_factory=dict)
    high_52w: Decimal | None = None
    low_52w: Decimal | None = None
    distance_to_52w_high_pct: Decimal | None = None
    distance_to_52w_low_pct: Decimal | None = None
    warnings: list[str] = Field(default_factory=list)


class QuoteResponse(BaseModel):
    """Latest quote snapshot for a symbol."""

    symbol: str
    price: Decimal | None
    previous_close: Decimal | None
    change_pct: Decimal | None
    volume: int | None
    as_of: datetime | None
    data_status: DataStatus


class QuotesListResponse(BaseModel):
    """Collection of latest quotes."""

    items: list[QuoteResponse]
    warnings: list[str] = Field(default_factory=list)


class Nifty50StockItem(BaseModel):
    """NIFTY 50 catalog entry enriched with current quote and tracking status."""

    symbol: str
    company_name: str
    sector: str | None = None
    price: Decimal | None = None
    previous_close: Decimal | None = None
    change_pct: Decimal | None = None
    volume: int | None = None
    as_of: datetime | None = None
    is_tracked: bool = False
    data_status: DataStatus = DataStatus.PENDING_DATA


class Nifty50ListResponse(BaseModel):
    """Live overview of the NIFTY 50 constituent list with optional current prices."""

    effective_from: date
    items: list[Nifty50StockItem]
    total: int
    warnings: list[str] = Field(default_factory=list)


class LiveCandleResponse(BaseModel):
    """Transient OHLCV candle fetched directly from provider (not persisted in DB)."""

    candle_date: date
    open_price: Decimal
    high_price: Decimal
    low_price: Decimal
    close_price: Decimal
    adj_close: Decimal | None = None
    volume: int = 0


class LiveStockPreviewResponse(BaseModel):
    """Read-only live market data + indicators for scouting without writing to DB."""

    symbol: str
    company_name: str | None = None
    sector: str | None = None
    provider: str
    days: int
    latest_price: Decimal | None = None
    previous_close: Decimal | None = None
    change_pct: Decimal | None = None
    period_returns: dict[str, PeriodReturn | None] = Field(default_factory=dict)
    period_returns_summary: str = ""
    candles: list[LiveCandleResponse] = Field(default_factory=list)
    indicators: IndicatorSnapshot | None = None
    warnings: list[str] = Field(default_factory=list)
    fetched_at: datetime


class MarketSyncRequest(BaseModel):
    """Request payload for triggering a market data sync."""

    symbols: list[str] | None = Field(
        default=None,
        description="Optional explicit symbol list. If omitted, syncs active universe + benchmark + index.",
    )
    start_date: date | None = None
    end_date: date | None = None
    lookback_days: int = Field(default=30, ge=5, le=1825)


class MarketSyncResponse(BaseModel):
    """Summary returned after a market data sync run."""

    provider: str
    requested_symbols: int
    synced_symbols: int
    failed_symbols: list[str]
    stale_symbols: list[str]
    candles_upserted: int
    candles_rejected: int
    anomalies_flagged: int
    warnings: list[str]
    completed_at: datetime


class MarketCronSyncResponse(BaseModel):
    """Summary returned after a scheduled morning/evening market data cron sync."""

    slot: str
    nifty50_total: int
    nifty50_refreshed: int
    nifty50_warnings: list[str] = Field(default_factory=list)
    candles_sync: MarketSyncResponse


class SeedUniverseResponse(BaseModel):
    """Summary returned after seeding the NIFTY 50 universe and calendar."""

    universe_version: str
    stocks_created: int
    stocks_existing: int
    constituents_created: int
    calendar_days_created: int


class MarketStatusResponse(BaseModel):
    """Overall freshness and operational health of market data."""

    overall_status: DataStatus
    provider: str
    total_stocks: int
    fresh_stocks: int
    stale_stocks: int
    pending_stocks: int
    error_stocks: int
    stale_symbols: list[str]
    last_synced_at: datetime | None
    latest_candle_date: date | None
    benchmark_symbol: str
    context_index_symbol: str
    is_trading_day_today: bool
    warnings: list[str]


class BenchmarkSeriesResponse(BaseModel):
    """Benchmark (NIFTYBEES.NS) and index context (^NSEI) candles and indicators."""

    benchmark_symbol: str
    context_index_symbol: str
    benchmark_candles: list[MarketCandleResponse]
    benchmark_indicators: IndicatorSnapshot | None
    context_candles: list[MarketCandleResponse]
    context_indicators: IndicatorSnapshot | None


class MarketCalendarDayResponse(BaseModel):
    """API response schema for a market calendar row."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    exchange: str
    trade_date: date
    is_trading_day: bool
    holiday_name: str | None
    session_open_ist: time
    session_close_ist: time
    source: str
