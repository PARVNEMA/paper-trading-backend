"""Hardened yfinance market data adapter.

Controls implemented per product plan section 4.1:
- Batch downloading in chunks of 10–15 tickers with ``threads=False``
- ``auto_adjust=False`` and ``actions=True`` to capture raw OHLC + adj_close + splits/dividends
- Exponential backoff with jitter on 429 / timeouts / empty frames
- Per-symbol circuit breaker after consecutive failures
- All synchronous yfinance calls isolated via ``asyncio.to_thread``
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.domains.market_data.providers.base import CandleData, QuoteData

logger = logging.getLogger(__name__)


def _to_decimal(value: Any, *, precision: str = "0.0001") -> Decimal | None:
    """Safely convert a pandas/numpy scalar to a quantized ``Decimal``."""
    if value is None:
        return None
    try:
        float_val = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(float_val) or math.isinf(float_val):
        return None
    return Decimal(str(float_val)).quantize(Decimal(precision))


def _to_int(value: Any) -> int:
    """Safely convert a pandas/numpy scalar to ``int``."""
    if value is None:
        return 0
    try:
        float_val = float(value)
    except (TypeError, ValueError):
        return 0
    if math.isnan(float_val) or math.isinf(float_val):
        return 0
    return int(round(float_val))


def _chunk_symbols(symbols: list[str], batch_size: int) -> list[list[str]]:
    """Split symbols into bounded batches."""
    size = max(1, batch_size)
    return [symbols[i : i + size] for i in range(0, len(symbols), size)]


def _extract_symbol_frame(df: Any, symbol: str, batch_len: int) -> Any | None:
    """Extract a single-symbol DataFrame from a yfinance download result."""
    if df is None or getattr(df, "empty", True):
        return None

    columns = getattr(df, "columns", None)
    if columns is None:
        return None

    # MultiIndex handling (yfinance >= 0.2.x returns MultiIndex columns for batch downloads)
    nlevels = getattr(columns, "nlevels", 1)
    if nlevels > 1:
        level_0 = set(columns.get_level_values(0))
        level_1 = set(columns.get_level_values(1))
        if symbol in level_0:
            sub = df[symbol]
            return None if getattr(sub, "empty", True) else sub
        if symbol in level_1:
            sub = df.xs(symbol, axis=1, level=1)
            return None if getattr(sub, "empty", True) else sub
        return None

    if batch_len == 1:
        return df
    return None


def _parse_frame_to_candles(
    frame: Any,
    symbol: str,
    provider_name: str,
    *,
    interval: str = "1d",
) -> list[CandleData]:
    """Convert a single-symbol OHLCV DataFrame into ``list[CandleData]``."""
    candles: list[CandleData] = []
    if frame is None or getattr(frame, "empty", True):
        return candles

    for idx, row in frame.iterrows():
        candle_date = idx.date() if hasattr(idx, "date") else date.fromisoformat(str(idx)[:10])

        open_p = _to_decimal(row.get("Open"))
        high_p = _to_decimal(row.get("High"))
        low_p = _to_decimal(row.get("Low"))
        close_p = _to_decimal(row.get("Close"))

        # Skip rows where all OHLC values are missing (e.g., holiday padding in multi-ticker join)
        if open_p is None and high_p is None and low_p is None and close_p is None:
            continue

        if open_p is None or high_p is None or low_p is None or close_p is None:
            logger.warning("Incomplete OHLC row skipped for %s on %s", symbol, candle_date)
            continue

        adj_close = _to_decimal(row.get("Adj Close"))
        volume = _to_int(row.get("Volume"))
        dividends = _to_decimal(row.get("Dividends")) or Decimal("0")
        stock_splits = _to_decimal(row.get("Stock Splits"), precision="0.000001") or Decimal("0")

        candles.append(
            CandleData(
                symbol=symbol,
                candle_date=candle_date,
                open_price=open_p,
                high_price=high_p,
                low_price=low_p,
                close_price=close_p,
                adj_close=adj_close,
                volume=volume,
                dividends=dividends,
                stock_splits=stock_splits,
                provider=provider_name,
                interval=interval,
            )
        )

    candles.sort(key=lambda c: c.candle_date)
    return candles


def _sync_yf_download(
    symbols: list[str],
    start: date,
    end_exclusive: date,
    *,
    interval: str = "1d",
) -> Any:
    """Synchronous yfinance batch download executed inside ``asyncio.to_thread``."""
    import yfinance as yf

    return yf.download(
        tickers=symbols if len(symbols) > 1 else symbols[0],
        start=start.isoformat(),
        end=end_exclusive.isoformat(),
        interval=interval,
        auto_adjust=False,
        actions=True,
        threads=False,
        progress=False,
        group_by="ticker",
    )


class YFinanceProvider:
    """Resilient ``yfinance`` implementation of ``MarketDataProvider``."""

    provider_name = "yfinance"

    def __init__(
        self,
        *,
        batch_size: int = 12,
        max_retries: int = 3,
        base_backoff_seconds: float = 2.0,
        circuit_breaker_threshold: int = 3,
    ) -> None:
        self.batch_size = max(1, batch_size)
        self.max_retries = max(1, max_retries)
        self.base_backoff_seconds = max(0.0, base_backoff_seconds)
        self.circuit_breaker_threshold = max(1, circuit_breaker_threshold)
        self._failure_counts: dict[str, int] = {}

    def is_circuit_open(self, symbol: str) -> bool:
        """Return ``True`` if consecutive failures have tripped the circuit breaker."""
        return self._failure_counts.get(symbol, 0) >= self.circuit_breaker_threshold

    def get_failure_count(self, symbol: str) -> int:
        """Return consecutive failure count for ``symbol``."""
        return self._failure_counts.get(symbol, 0)

    def reset_circuit(self, symbol: str | None = None) -> None:
        """Reset failure counters for one symbol or all symbols."""
        if symbol is None:
            self._failure_counts.clear()
        else:
            self._failure_counts.pop(symbol, None)

    def _record_failure(self, symbol: str) -> None:
        self._failure_counts[symbol] = self._failure_counts.get(symbol, 0) + 1

    def _record_success(self, symbol: str) -> None:
        self._failure_counts[symbol] = 0

    def _compute_backoff(self, attempt: int) -> float:
        """Exponential backoff (e.g., 2s -> 5s -> 12s) with bounded jitter."""
        base = self.base_backoff_seconds * (2.5 ** (attempt - 1))
        jitter = random.uniform(0.0, min(1.0, base * 0.25))  # noqa: S311
        return base + jitter

    async def _download_batch_with_retry(
        self,
        batch: list[str],
        start: date,
        end: date,
        *,
        interval: str = "1d",
    ) -> dict[str, list[CandleData]]:
        """Download a batch with retries and exponential backoff."""
        end_exclusive = end + timedelta(days=1)
        last_error: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                if interval == "1d":
                    raw_df = await asyncio.to_thread(_sync_yf_download, batch, start, end_exclusive)
                else:
                    raw_df = await asyncio.to_thread(
                        _sync_yf_download,
                        batch,
                        start,
                        end_exclusive,
                        interval=interval,
                    )
                if raw_df is None or getattr(raw_df, "empty", True):
                    logger.warning(
                        "Empty dataframe from yfinance for batch %s (attempt %d/%d)",
                        batch,
                        attempt,
                        self.max_retries,
                    )
                    if attempt < self.max_retries:
                        await asyncio.sleep(self._compute_backoff(attempt))
                        continue
                    for symbol in batch:
                        self._record_failure(symbol)
                    return {symbol: [] for symbol in batch}

                result: dict[str, list[CandleData]] = {}
                for symbol in batch:
                    frame = _extract_symbol_frame(raw_df, symbol, len(batch))
                    candles = _parse_frame_to_candles(frame, symbol, self.provider_name, interval=interval)
                    if candles:
                        self._record_success(symbol)
                    else:
                        self._record_failure(symbol)
                    result[symbol] = candles
                return result
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "yfinance download failed for batch %s (attempt %d/%d): %s",
                    batch,
                    attempt,
                    self.max_retries,
                    exc,
                )
                if attempt < self.max_retries:
                    await asyncio.sleep(self._compute_backoff(attempt))

        logger.error("yfinance exhausted retries for batch %s: %s", batch, last_error)
        for symbol in batch:
            self._record_failure(symbol)
        return {symbol: [] for symbol in batch}

    async def get_history(
        self,
        symbols: list[str],
        start: date,
        end: date,
        *,
        interval: str = "1d",
    ) -> dict[str, list[CandleData]]:
        """Fetch OHLCV candles for ``symbols`` at ``interval`` in rate-limited batches."""
        if not symbols or start > end:
            return {}

        results: dict[str, list[CandleData]] = {}
        active_symbols: list[str] = []
        for symbol in symbols:
            if self.is_circuit_open(symbol):
                logger.warning("Circuit open for %s; skipping fetch and returning empty list", symbol)
                results[symbol] = []
            else:
                active_symbols.append(symbol)

        for batch in _chunk_symbols(active_symbols, self.batch_size):
            batch_result = await self._download_batch_with_retry(batch, start, end, interval=interval)
            results.update(batch_result)

        return results

    async def get_daily_history(
        self,
        symbols: list[str],
        start: date,
        end: date,
    ) -> dict[str, list[CandleData]]:
        """Fetch daily OHLCV candles for ``symbols`` in rate-limited batches."""
        return await self.get_history(symbols, start, end, interval="1d")

    async def get_benchmark_history(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> list[CandleData]:
        """Fetch daily OHLCV candles for a benchmark ETF or market index."""
        data = await self.get_daily_history([symbol], start, end)
        return data.get(symbol, [])

    async def get_latest_quotes(self, symbols: list[str]) -> dict[str, QuoteData]:
        """Derive latest quotes from recent 7-day daily history (avoids extra API endpoints)."""
        if not symbols:
            return {}

        today = datetime.now(UTC).date()
        start = today - timedelta(days=10)
        history = await self.get_daily_history(symbols, start, today)
        quotes: dict[str, QuoteData] = {}

        for symbol in symbols:
            candles = history.get(symbol, [])
            if not candles:
                quotes[symbol] = QuoteData(
                    symbol=symbol,
                    price=None,
                    previous_close=None,
                    change_pct=None,
                    volume=None,
                    as_of=None,
                )
                continue

            latest = candles[-1]
            prev = candles[-2] if len(candles) >= 2 else None
            change_pct: Decimal | None = None
            if prev and prev.close_price > 0:
                change_pct = (((latest.close_price - prev.close_price) / prev.close_price) * Decimal("100")).quantize(
                    Decimal("0.01")
                )

            as_of = datetime.combine(latest.candle_date, datetime.min.time(), tzinfo=UTC)
            quotes[symbol] = QuoteData(
                symbol=symbol,
                price=latest.close_price,
                previous_close=prev.close_price if prev else None,
                change_pct=change_pct,
                volume=latest.volume,
                as_of=as_of,
            )

        return quotes
