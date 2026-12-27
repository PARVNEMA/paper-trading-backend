"""Market data provider protocol and shared immutable dataclasses."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class CandleData:
    """Normalized daily OHLCV candle returned by a ``MarketDataProvider``."""

    symbol: str
    candle_date: date
    open_price: Decimal
    high_price: Decimal
    low_price: Decimal
    close_price: Decimal
    adj_close: Decimal | None
    volume: int
    dividends: Decimal = Decimal("0")
    stock_splits: Decimal = Decimal("0")
    provider: str = "yfinance"
    interval: str = "1d"


@dataclass(frozen=True)
class QuoteData:
    """Normalized latest quote returned by a ``MarketDataProvider``."""

    symbol: str
    price: Decimal | None
    previous_close: Decimal | None
    change_pct: Decimal | None
    volume: int | None
    as_of: datetime | None


class MarketDataProvider(Protocol):
    """Protocol implemented by all market data providers (e.g., ``YFinanceProvider``)."""

    provider_name: str

    async def get_daily_history(
        self,
        symbols: list[str],
        start: date,
        end: date,
    ) -> dict[str, list[CandleData]]:
        """Fetch daily OHLCV candles for ``symbols`` within ``[start, end]``."""
        ...

    async def get_latest_quotes(self, symbols: list[str]) -> dict[str, QuoteData]:
        """Fetch latest available quote snapshots for ``symbols``."""
        ...

    async def get_benchmark_history(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> list[CandleData]:
        """Fetch daily OHLCV candles for a single benchmark or index symbol."""
        ...
