"""Pluggable cost model (slippage + flat fee) for paper execution.

All arithmetic uses ``Decimal`` quantized cleanly — never ``float``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

from app.domains.trading.models import OrderSide

_TWO_DP = Decimal("0.01")
_FOUR_DP = Decimal("0.0001")


@dataclass(frozen=True)
class CostBreakdown:
    """Detailed cost and cash-impact calculation for a single fill."""

    raw_price: Decimal
    fill_price: Decimal
    slippage_per_share: Decimal
    slippage_amount: Decimal
    fee_amount: Decimal
    gross_value: Decimal
    net_cash_impact: Decimal


class ChargeCalculator(Protocol):
    """Protocol for pluggable brokerage/slippage/statutory charge calculators."""

    @property
    def slippage_pct(self) -> Decimal:
        """Configured adverse slippage fraction (e.g. ``Decimal('0.001')`` = 0.10%)."""
        ...

    @property
    def flat_fee(self) -> Decimal:
        """Configured flat brokerage/charge per filled order."""
        ...

    def estimate_trade_costs(
        self,
        side: OrderSide,
        quantity: int,
        raw_price: Decimal,
        *,
        apply_slippage: bool = True,
    ) -> CostBreakdown:
        """Compute adjusted fill price, slippage, flat fee, and signed cash impact."""
        ...


class FlatCostCalculator:
    """V1 cost model: configurable adverse slippage % + flat fee per fill."""

    def __init__(
        self,
        slippage_pct: Decimal = Decimal("0.001"),
        flat_fee: Decimal = Decimal("20.00"),
    ) -> None:
        if slippage_pct < Decimal("0"):
            raise ValueError("slippage_pct must be non-negative")
        if flat_fee < Decimal("0"):
            raise ValueError("flat_fee must be non-negative")
        self._slippage_pct = slippage_pct
        self._flat_fee = flat_fee.quantize(_TWO_DP, rounding=ROUND_HALF_UP)

    @property
    def slippage_pct(self) -> Decimal:
        return self._slippage_pct

    @property
    def flat_fee(self) -> Decimal:
        return self._flat_fee

    def estimate_trade_costs(
        self,
        side: OrderSide,
        quantity: int,
        raw_price: Decimal,
        *,
        apply_slippage: bool = True,
    ) -> CostBreakdown:
        """Return adverse fill price and exact cash impact.

        - For ``BUY``: cash impact is negative (``-(gross + fee)``).
        - For ``SELL``: cash impact is positive (``gross - fee``).
        """
        if quantity <= 0:
            raise ValueError("quantity must be strictly positive")
        if raw_price <= Decimal("0"):
            raise ValueError("raw_price must be strictly positive")

        raw_q = raw_price.quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
        if apply_slippage and self._slippage_pct > Decimal("0"):
            if side == OrderSide.BUY:
                fill_price = (raw_q * (Decimal("1") + self._slippage_pct)).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
            else:
                fill_price = (raw_q * (Decimal("1") - self._slippage_pct)).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
        else:
            fill_price = raw_q

        slippage_per_share = abs(fill_price - raw_q).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
        qty_dec = Decimal(quantity)
        gross_value = (fill_price * qty_dec).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        slippage_amount = (slippage_per_share * qty_dec).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        fee_amount = self._flat_fee

        net_cash_impact = -(gross_value + fee_amount) if side == OrderSide.BUY else gross_value - fee_amount

        return CostBreakdown(
            raw_price=raw_q,
            fill_price=fill_price,
            slippage_per_share=slippage_per_share,
            slippage_amount=slippage_amount,
            fee_amount=fee_amount,
            gross_value=gross_value,
            net_cash_impact=net_cash_impact.quantize(_TWO_DP, rounding=ROUND_HALF_UP),
        )
