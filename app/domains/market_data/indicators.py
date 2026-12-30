"""Deterministic technical indicator calculator.

Computes from daily OHLCV candles (zero external API or FastAPI dependencies):
- EMA 20, EMA 50
- RSI (14) using Wilder smoothing
- ATR (14) using Wilder smoothing
- 20-day average volume & volume ratio
- 5-day and 20-day percentage returns
- 52-week high/low and distances (%)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Protocol

from app.domains.market_data.schemas import IndicatorSnapshot, PeriodReturn

_PERIOD_HORIZONS: tuple[tuple[str, int], ...] = (
    ("1w", 7),
    ("1m", 30),
    ("3m", 90),
    ("6m", 180),
    ("8m", 240),
    ("12m", 365),
)

_TWO_DP = Decimal("0.01")
_FOUR_DP = Decimal("0.0001")
_HUNDRED = Decimal("100")


class CandleLike(Protocol):
    """Structural protocol accepted by indicator functions (matches both ORM and ``CandleData``)."""

    @property
    def candle_date(self) -> date: ...

    @property
    def open_price(self) -> Decimal: ...

    @property
    def high_price(self) -> Decimal: ...

    @property
    def low_price(self) -> Decimal: ...

    @property
    def close_price(self) -> Decimal: ...

    @property
    def volume(self) -> int: ...


@dataclass(frozen=True)
class _PricePoint:
    candle_date: date
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int


def compute_ema(values: list[Decimal], period: int) -> Decimal | None:
    """Compute the final Exponential Moving Average for ``period``."""
    if period <= 0 or len(values) < period:
        return None
    multiplier = Decimal("2") / Decimal(period + 1)
    ema = sum(values[:period], Decimal("0")) / Decimal(period)
    for value in values[period:]:
        ema = (value - ema) * multiplier + ema
    return ema.quantize(_FOUR_DP)


def compute_rsi(closes: list[Decimal], period: int = 14) -> Decimal | None:
    """Compute the final RSI using Wilder's smoothing method."""
    if period <= 0 or len(closes) <= period:
        return None

    gains: list[Decimal] = []
    losses: list[Decimal] = []
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(delta if delta > 0 else Decimal("0"))
        losses.append(-delta if delta < 0 else Decimal("0"))

    avg_gain = sum(gains[:period], Decimal("0")) / Decimal(period)
    avg_loss = sum(losses[:period], Decimal("0")) / Decimal(period)

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * Decimal(period - 1) + gains[i]) / Decimal(period)
        avg_loss = (avg_loss * Decimal(period - 1) + losses[i]) / Decimal(period)

    if avg_loss == 0:
        return Decimal("100.00") if avg_gain > 0 else Decimal("50.00")

    rs = avg_gain / avg_loss
    rsi = _HUNDRED - (_HUNDRED / (Decimal("1") + rs))
    return rsi.quantize(_TWO_DP)


def compute_atr(points: list[_PricePoint], period: int = 14) -> Decimal | None:
    """Compute the final Average True Range (ATR) using Wilder's smoothing."""
    if period <= 0 or len(points) <= period:
        return None

    true_ranges: list[Decimal] = []
    for i in range(1, len(points)):
        curr = points[i]
        prev_close = points[i - 1].close
        tr = max(
            curr.high - curr.low,
            abs(curr.high - prev_close),
            abs(curr.low - prev_close),
        )
        true_ranges.append(tr)

    atr = sum(true_ranges[:period], Decimal("0")) / Decimal(period)
    for tr in true_ranges[period:]:
        atr = (atr * Decimal(period - 1) + tr) / Decimal(period)
    return atr.quantize(_FOUR_DP)


def _compute_return_pct(closes: list[Decimal], lookback: int) -> Decimal | None:
    if len(closes) <= lookback:
        return None
    base = closes[-(lookback + 1)]
    if base <= 0:
        return None
    return (((closes[-1] - base) / base) * _HUNDRED).quantize(_TWO_DP)


def _build_period_return(latest_close: Decimal, base_date: date, base_close: Decimal) -> PeriodReturn | None:
    if base_close <= 0:
        return None
    change = (latest_close - base_close).quantize(_TWO_DP)
    change_pct = (((latest_close - base_close) / base_close) * _HUNDRED).quantize(_TWO_DP)
    return PeriodReturn(
        base_date=base_date,
        base_close=base_close.quantize(_TWO_DP),
        change=change,
        change_pct=change_pct,
    )


def compute_period_returns(
    daily_candles: Sequence[CandleLike],
    weekly_candles: Sequence[CandleLike] | None = None,
) -> tuple[date | None, Decimal | None, dict[str, PeriodReturn | None]]:
    """Compute Groww-style 1D/1W/1M/3M/6M/12M returns from daily + weekly candles.

    ``1d`` uses the previous trading day close from ``daily_candles``.
    ``1w``-``12m`` pick the latest candle on or before ``latest_date - timedelta(days=N)``
    from the combined series (daily preferred over weekly on matching dates).
    """
    daily_ordered = sorted(daily_candles, key=lambda c: c.candle_date)
    weekly_ordered = sorted(weekly_candles, key=lambda c: c.candle_date) if weekly_candles else []

    if not daily_ordered and not weekly_ordered:
        return None, None, {}

    latest_candle = daily_ordered[-1] if daily_ordered else weekly_ordered[-1]
    latest_date = latest_candle.candle_date
    latest_close = latest_candle.close_price

    results: dict[str, PeriodReturn | None] = {}
    if len(daily_ordered) >= 2:
        prev_daily = daily_ordered[-2]
        results["1d"] = _build_period_return(latest_close, prev_daily.candle_date, prev_daily.close_price)
    else:
        results["1d"] = None

    by_date: dict[date, Decimal] = {}
    for c in weekly_ordered:
        by_date[c.candle_date] = c.close_price
    for c in daily_ordered:
        by_date[c.candle_date] = c.close_price
    combined_dates = sorted(by_date)

    for label, days in _PERIOD_HORIZONS:
        target_date = latest_date - timedelta(days=days)
        candidate_date: date | None = None
        for d in combined_dates:
            if d <= target_date:
                candidate_date = d
            else:
                break
        if candidate_date is None:
            results[label] = None
        else:
            results[label] = _build_period_return(latest_close, candidate_date, by_date[candidate_date])

    return latest_date, latest_close.quantize(_FOUR_DP), results


def compute_daily_window(
    daily_candles: Sequence[CandleLike],
    *,
    days: int = 7,
) -> list[dict[str, str | None]]:
    """Return the last ``days`` trading sessions with close, change, and change_pct."""
    ordered = sorted(daily_candles, key=lambda c: c.candle_date)
    if not ordered:
        return []
    start_idx = max(0, len(ordered) - days)
    window: list[dict[str, str | None]] = []
    for idx in range(start_idx, len(ordered)):
        curr = ordered[idx]
        close = curr.close_price.quantize(_TWO_DP)
        change_str: str | None = None
        change_pct_str: str | None = None
        if idx > 0 and ordered[idx - 1].close_price > 0:
            prev_close = ordered[idx - 1].close_price
            diff = (curr.close_price - prev_close).quantize(_TWO_DP)
            pct = (((curr.close_price - prev_close) / prev_close) * _HUNDRED).quantize(_TWO_DP)
            change_str = f"{diff:+.2f}"
            change_pct_str = f"{pct:+.2f}"
        window.append(
            {
                "date": curr.candle_date.isoformat(),
                "close": f"{close:.2f}",
                "change": change_str,
                "change_pct": change_pct_str,
            }
        )
    return window


def format_daily_window(daily_window: Sequence[dict[str, str | None]]) -> str:
    """Format the 1d-7d daily session list into a single compact line for LLM input."""
    if not daily_window:
        return "n/a"
    parts: list[str] = []
    for item in daily_window:
        pct = item.get("change_pct")
        if pct is not None:
            parts.append(f"{item['date']}:{item['close']} ({pct}%)")
        else:
            parts.append(f"{item['date']}:{item['close']}")
    return " | ".join(parts)


def format_period_returns(period_returns: dict[str, Any]) -> str:
    """Render Groww-style period returns as a compact token-efficient line."""
    labels = ("1d", "1w", "1m", "3m", "6m", "8m", "12m")
    parts: list[str] = []
    for label in labels:
        item = period_returns.get(label)
        if not item:
            parts.append(f"{label.upper()}=n/a")
            continue
        if isinstance(item, PeriodReturn):
            change = item.change
            change_pct = item.change_pct
        elif isinstance(item, dict):
            raw_change = item.get("change")
            raw_pct = item.get("change_pct")
            if raw_change is None or raw_pct is None:
                parts.append(f"{label.upper()}=n/a")
                continue
            change = Decimal(str(raw_change))
            change_pct = Decimal(str(raw_pct))
        else:
            parts.append(f"{label.upper()}=n/a")
            continue
        parts.append(f"{label.upper()}={change:+.2f} ({change_pct:+.2f}%)")
    return ", ".join(parts)


def calculate_indicators(symbol: str, candles: Sequence[CandleLike]) -> IndicatorSnapshot:
    """Calculate the full Phase 1 indicator snapshot for ``symbol``."""
    ordered = sorted(candles, key=lambda c: c.candle_date)
    if not ordered:
        return IndicatorSnapshot(
            symbol=symbol,
            as_of_date=None,
            close_price=None,
            candles_count=0,
            warnings=["No valid candles available"],
        )

    points = [
        _PricePoint(
            candle_date=c.candle_date,
            high=c.high_price,
            low=c.low_price,
            close=c.close_price,
            volume=c.volume,
        )
        for c in ordered
    ]
    closes = [p.close for p in points]
    latest = points[-1]
    warnings: list[str] = []

    ema_20 = compute_ema(closes, 20)
    ema_50 = compute_ema(closes, 50)
    rsi_14 = compute_rsi(closes, 14)
    atr_14 = compute_atr(points, 14)

    if len(points) < 50:
        warnings.append(f"Insufficient history for EMA50 ({len(points)}/50 candles)")

    volume_avg_20: Decimal | None = None
    volume_ratio: Decimal | None = None
    if len(points) >= 20:
        recent_vols = [Decimal(p.volume) for p in points[-20:]]
        avg_vol = sum(recent_vols, Decimal("0")) / Decimal(20)
        volume_avg_20 = avg_vol.quantize(_TWO_DP)
        if avg_vol > 0:
            volume_ratio = (Decimal(latest.volume) / avg_vol).quantize(_TWO_DP)

    window_52w = points[-252:]
    high_52w = max(p.high for p in window_52w).quantize(_FOUR_DP)
    low_52w = min(p.low for p in window_52w).quantize(_FOUR_DP)

    dist_high_pct: Decimal | None = None
    dist_low_pct: Decimal | None = None
    if high_52w > 0:
        dist_high_pct = (((latest.close - high_52w) / high_52w) * _HUNDRED).quantize(_TWO_DP)
    if low_52w > 0:
        dist_low_pct = (((latest.close - low_52w) / low_52w) * _HUNDRED).quantize(_TWO_DP)

    return IndicatorSnapshot(
        symbol=symbol,
        as_of_date=latest.candle_date,
        close_price=latest.close.quantize(_FOUR_DP),
        candles_count=len(points),
        ema_20=ema_20,
        ema_50=ema_50,
        rsi_14=rsi_14,
        atr_14=atr_14,
        volume_avg_20=volume_avg_20,
        volume_ratio=volume_ratio,
        return_5d_pct=_compute_return_pct(closes, 5),
        return_20d_pct=_compute_return_pct(closes, 20),
        high_52w=high_52w,
        low_52w=low_52w,
        distance_to_52w_high_pct=dist_high_pct,
        distance_to_52w_low_pct=dist_low_pct,
        warnings=warnings,
    )
