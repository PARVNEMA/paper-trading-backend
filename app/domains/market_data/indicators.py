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
from datetime import date
from decimal import Decimal
from typing import Protocol

from app.domains.market_data.schemas import IndicatorSnapshot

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
