"""Unit tests for deterministic technical indicators."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from app.domains.market_data.indicators import calculate_indicators, compute_ema, compute_rsi
from app.domains.market_data.providers.base import CandleData


def _build_uptrend_candles(count: int) -> list[CandleData]:
    candles: list[CandleData] = []
    start = date(2026, 1, 1)
    for i in range(count):
        base = Decimal("100") + Decimal(i)
        candles.append(
            CandleData(
                symbol="INFY.NS",
                candle_date=start + timedelta(days=i),
                open_price=base,
                high_price=base + Decimal("3"),
                low_price=base - Decimal("1"),
                close_price=base + Decimal("2"),
                adj_close=base + Decimal("2"),
                volume=10000 + (i * 100),
            )
        )
    return candles


def test_empty_candles_returns_warning() -> None:
    snap = calculate_indicators("INFY.NS", [])
    assert snap.candles_count == 0
    assert snap.as_of_date is None
    assert snap.warnings == ["No valid candles available"]


def test_insufficient_history_warns_for_ema50() -> None:
    candles = _build_uptrend_candles(25)
    snap = calculate_indicators("INFY.NS", candles)
    assert snap.ema_20 is not None
    assert snap.ema_50 is None
    assert snap.rsi_14 == Decimal("100.00")
    assert snap.atr_14 is not None
    assert snap.volume_avg_20 is not None
    assert snap.volume_ratio is not None
    assert any("EMA50" in w for w in snap.warnings)


def test_full_history_computes_all_indicators() -> None:
    candles = _build_uptrend_candles(60)
    snap = calculate_indicators("INFY.NS", candles)
    assert snap.candles_count == 60
    assert snap.ema_20 is not None
    assert snap.ema_50 is not None
    assert snap.ema_20 > snap.ema_50  # consistent uptrend
    assert snap.rsi_14 is not None
    assert snap.atr_14 is not None
    assert snap.return_5d_pct is not None and snap.return_5d_pct > 0
    assert snap.return_20d_pct is not None and snap.return_20d_pct > 0
    assert snap.high_52w is not None
    assert snap.low_52w is not None
    assert snap.distance_to_52w_high_pct is not None
    assert snap.distance_to_52w_low_pct is not None
    assert snap.warnings == []


def test_ema_and_rsi_edge_cases() -> None:
    assert compute_ema([Decimal("10")], 20) is None
    assert compute_rsi([Decimal("10")] * 5, 14) is None
    assert compute_rsi([Decimal("10")] * 20, 14) == Decimal("50.00")
