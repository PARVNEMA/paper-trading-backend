"""Pure OHLCV sanity validation and anomaly detection.

Rules from product plan section 4.1:
- Reject candles where:
  - ``open <= 0`` or ``high <= 0`` or ``low <= 0`` or ``close <= 0``
  - ``volume < 0``
  - ``high < max(open, close)``
  - ``low > min(open, close)``
- Flag single-day jumps ``> 20%`` (configurable) as potential split/unadjusted anomalies.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.domains.market_data.providers.base import CandleData


@dataclass(frozen=True)
class ValidatedCandle:
    """Validation outcome for a single candle."""

    candle: CandleData
    is_valid: bool
    has_anomaly: bool
    rejection_reason: str | None = None
    anomaly_reason: str | None = None


@dataclass(frozen=True)
class CandleValidationBatchResult:
    """Aggregated validation results for a sorted symbol series."""

    valid_candles: list[ValidatedCandle]
    rejected_candles: list[ValidatedCandle]
    anomaly_count: int


def validate_single_candle(
    candle: CandleData,
    *,
    previous_close: Decimal | None = None,
    jump_anomaly_pct: Decimal = Decimal("20"),
) -> ValidatedCandle:
    """Validate a single OHLCV candle and check for single-day jump anomalies."""
    if candle.open_price <= 0:
        return ValidatedCandle(candle=candle, is_valid=False, has_anomaly=False, rejection_reason="open <= 0")
    if candle.high_price <= 0:
        return ValidatedCandle(candle=candle, is_valid=False, has_anomaly=False, rejection_reason="high <= 0")
    if candle.low_price <= 0:
        return ValidatedCandle(candle=candle, is_valid=False, has_anomaly=False, rejection_reason="low <= 0")
    if candle.close_price <= 0:
        return ValidatedCandle(candle=candle, is_valid=False, has_anomaly=False, rejection_reason="close <= 0")
    if candle.volume < 0:
        return ValidatedCandle(candle=candle, is_valid=False, has_anomaly=False, rejection_reason="volume < 0")
    if candle.high_price < max(candle.open_price, candle.close_price):
        return ValidatedCandle(
            candle=candle,
            is_valid=False,
            has_anomaly=False,
            rejection_reason="high < max(open, close)",
        )
    if candle.low_price > min(candle.open_price, candle.close_price):
        return ValidatedCandle(
            candle=candle,
            is_valid=False,
            has_anomaly=False,
            rejection_reason="low > min(open, close)",
        )

    has_anomaly = False
    anomaly_reason: str | None = None
    if previous_close is not None and previous_close > 0:
        pct_change = abs((candle.close_price - previous_close) / previous_close) * Decimal("100")
        if pct_change > jump_anomaly_pct:
            has_anomaly = True
            anomaly_reason = (
                f"Single-day close jump of {pct_change.quantize(Decimal('0.01'))}% "
                f"exceeds threshold {jump_anomaly_pct}% (possible split/unadjusted data)"
            )

    return ValidatedCandle(
        candle=candle,
        is_valid=True,
        has_anomaly=has_anomaly,
        anomaly_reason=anomaly_reason,
    )


def validate_candle_series(
    candles: list[CandleData],
    *,
    jump_anomaly_pct: Decimal = Decimal("20"),
) -> CandleValidationBatchResult:
    """Validate a chronological series of candles for a single symbol."""
    ordered = sorted(candles, key=lambda c: c.candle_date)
    valid_candles: list[ValidatedCandle] = []
    rejected_candles: list[ValidatedCandle] = []
    anomaly_count = 0
    prev_close: Decimal | None = None

    for candle in ordered:
        outcome = validate_single_candle(
            candle,
            previous_close=prev_close,
            jump_anomaly_pct=jump_anomaly_pct,
        )
        if outcome.is_valid:
            valid_candles.append(outcome)
            if outcome.has_anomaly:
                anomaly_count += 1
            prev_close = candle.close_price
        else:
            rejected_candles.append(outcome)

    return CandleValidationBatchResult(
        valid_candles=valid_candles,
        rejected_candles=rejected_candles,
        anomaly_count=anomaly_count,
    )
