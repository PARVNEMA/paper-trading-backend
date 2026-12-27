"""Unit tests for FlatCostCalculator."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.domains.trading.charges import FlatCostCalculator
from app.domains.trading.models import OrderSide


def test_buy_applies_adverse_slippage_and_flat_fee() -> None:
    calc = FlatCostCalculator(slippage_pct=Decimal("0.001"), flat_fee=Decimal("20.00"))
    cost = calc.estimate_trade_costs(OrderSide.BUY, quantity=10, raw_price=Decimal("1000.00"))

    assert cost.raw_price == Decimal("1000.0000")
    assert cost.fill_price == Decimal("1001.0000")
    assert cost.slippage_amount == Decimal("10.00")
    assert cost.fee_amount == Decimal("20.00")
    assert cost.gross_value == Decimal("10010.00")
    assert cost.net_cash_impact == Decimal("-10030.00")


def test_sell_applies_adverse_slippage_and_flat_fee() -> None:
    calc = FlatCostCalculator(slippage_pct=Decimal("0.001"), flat_fee=Decimal("20.00"))
    cost = calc.estimate_trade_costs(OrderSide.SELL, quantity=10, raw_price=Decimal("1000.00"))

    assert cost.fill_price == Decimal("999.0000")
    assert cost.slippage_amount == Decimal("10.00")
    assert cost.fee_amount == Decimal("20.00")
    assert cost.gross_value == Decimal("9990.00")
    assert cost.net_cash_impact == Decimal("9970.00")


def test_limit_order_has_zero_slippage() -> None:
    calc = FlatCostCalculator(slippage_pct=Decimal("0.001"), flat_fee=Decimal("20.00"))
    cost = calc.estimate_trade_costs(OrderSide.BUY, quantity=5, raw_price=Decimal("500.00"), apply_slippage=False)

    assert cost.fill_price == Decimal("500.0000")
    assert cost.slippage_amount == Decimal("0.00")
    assert cost.net_cash_impact == Decimal("-2520.00")


def test_invalid_inputs_raise() -> None:
    calc = FlatCostCalculator()
    with pytest.raises(ValueError, match="quantity"):
        calc.estimate_trade_costs(OrderSide.BUY, quantity=0, raw_price=Decimal("100"))
    with pytest.raises(ValueError, match="raw_price"):
        calc.estimate_trade_costs(OrderSide.BUY, quantity=1, raw_price=Decimal("-10"))
