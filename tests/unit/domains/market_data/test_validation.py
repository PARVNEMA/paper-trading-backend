"""Unit tests for OHLCV candle sanity validation and anomaly detection."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from app.domains.market_data.providers.base import CandleData
from app.domains.market_data.validation import validate_candle_series, validate_single_candle


def _make_candle(
    *,
    day_offset: int = 0,
    o: str = "100",
    h: str = "105",
    low: str = "98",
    c: str = "103",
    v: int = 1000,
) -> CandleData:
    return CandleData(
        symbol="TCS.NS",
        candle_date=date(2026, 1, 1) + timedelta(days=day_offset),
        open_price=Decimal(o),
        high_price=Decimal(h),
        low_price=Decimal(low),
        close_price=Decimal(c),
        adj_close=Decimal(c),
        volume=v,
    )


def test_valid_candle_passes() -> None:
    res = validate_single_candle(_make_candle())
    assert res.is_valid is True
    assert res.has_anomaly is False
    assert res.rejection_reason is None


def test_rejects_invalid_ohlc_and_negative_values() -> None:
    assert validate_single_candle(_make_candle(h="99")).rejection_reason == "high < max(open, close)"
    assert validate_single_candle(_make_candle(low="101")).rejection_reason == "low > min(open, close)"
    assert validate_single_candle(_make_candle(o="0")).rejection_reason == "open <= 0"
    assert validate_single_candle(_make_candle(h="-1")).rejection_reason == "high <= 0"
    assert validate_single_candle(_make_candle(low="0")).rejection_reason == "low <= 0"
    assert validate_single_candle(_make_candle(c="0")).rejection_reason == "close <= 0"
    assert validate_single_candle(_make_candle(v=-10)).rejection_reason == "volume < 0"


def test_flags_single_day_jump_anomaly() -> None:
    candles = [
        _make_candle(day_offset=0, o="100", h="102", low="99", c="100"),
        _make_candle(day_offset=1, o="120", h="130", low="119", c="125"),  # +25% jump
        _make_candle(day_offset=2, o="125", h="126", low="124", c="124"),  # invalid? no, valid
        _make_candle(day_offset=3, o="124", h="100", low="120", c="122"),  # invalid high < open
    ]
    result = validate_candle_series(candles, jump_anomaly_pct=Decimal("20"))
    assert len(result.valid_candles) == 3
    assert len(result.rejected_candles) == 1
    assert result.anomaly_count == 1
    assert result.valid_candles[1].has_anomaly is True
    assert result.valid_candles[1].anomaly_reason is not None
