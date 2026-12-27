"""Unit tests for deterministic RiskValidator and sizing formula."""

from __future__ import annotations

from decimal import Decimal

from app.domains.trading.charges import FlatCostCalculator
from app.domains.trading.models import OrderSide
from app.domains.trading.risk import PortfolioRiskState, RiskConfig, RiskValidator


def _base_state(
    *,
    cash: Decimal = Decimal("100000.00"),
    equity: Decimal = Decimal("100000.00"),
    open_positions: int = 0,
    orders_today: int = 0,
    daily_loss_pct: Decimal = Decimal("0"),
    open_symbol_qty: int = 0,
    is_risk_exempt: bool = False,
) -> PortfolioRiskState:
    return PortfolioRiskState(
        available_cash=cash,
        total_equity=equity,
        open_positions_count=open_positions,
        orders_today_count=orders_today,
        daily_loss_pct=daily_loss_pct,
        open_symbol_quantity=open_symbol_qty,
        is_risk_exempt=is_risk_exempt,
    )


def test_sizing_formula_exact() -> None:
    # risk_amt = 100000 * 0.005 = 500; less 40 round-trip fee = 460
    # per_share_risk = (1000 - 950) + 0.001 * (1000 + 950) = 50 + 1.95 = 51.95
    # floor(460 / 51.95) = 8
    validator = RiskValidator(RiskConfig(), FlatCostCalculator(Decimal("0.001"), Decimal("20.00")))
    qty = validator.compute_risk_sized_qty(
        total_equity=Decimal("100000"),
        entry_price=Decimal("1000"),
        stop_loss=Decimal("950"),
    )
    assert qty == 8


def test_buy_requires_valid_stop_loss() -> None:
    validator = RiskValidator()
    res_missing = validator.validate_order(
        state=_base_state(),
        side=OrderSide.BUY,
        entry_price=Decimal("1000"),
        stop_loss=None,
    )
    assert not res_missing.passed

    res_above = validator.validate_order(
        state=_base_state(),
        side=OrderSide.BUY,
        entry_price=Decimal("1000"),
        stop_loss=Decimal("1000"),
    )
    assert not res_above.passed


def test_max_open_positions_enforced() -> None:
    validator = RiskValidator()
    res = validator.validate_order(
        state=_base_state(open_positions=3),
        side=OrderSide.BUY,
        entry_price=Decimal("1000"),
        stop_loss=Decimal("950"),
    )
    assert not res.passed
    assert res.rejection_reason is not None and "Max open positions" in res.rejection_reason


def test_max_daily_loss_cap_blocks_buys() -> None:
    validator = RiskValidator()
    res = validator.validate_order(
        state=_base_state(daily_loss_pct=Decimal("0.02")),
        side=OrderSide.BUY,
        entry_price=Decimal("1000"),
        stop_loss=Decimal("950"),
    )
    assert not res.passed
    assert res.rejection_reason is not None and "daily loss" in res.rejection_reason.lower()


def test_max_orders_per_day_blocks_buys() -> None:
    validator = RiskValidator()
    res = validator.validate_order(
        state=_base_state(orders_today=5),
        side=OrderSide.BUY,
        entry_price=Decimal("1000"),
        stop_loss=Decimal("950"),
    )
    assert not res.passed
    assert res.rejection_reason is not None and "new orders per day" in res.rejection_reason.lower()


def test_exposure_cap_limits_tight_stop() -> None:
    # With very tight stop, risk sizing allows many shares, but 35% of 100k = 35k caps qty.
    validator = RiskValidator()
    res = validator.validate_order(
        state=_base_state(),
        side=OrderSide.BUY,
        entry_price=Decimal("1000"),
        stop_loss=Decimal("998"),
    )
    assert res.passed
    # 35000 / 1001 = 34.96 -> 34
    assert res.approved_qty == 34


def test_benchmark_is_risk_exempt_but_checks_affordability() -> None:
    validator = RiskValidator()
    res = validator.validate_order(
        state=_base_state(
            cash=Decimal("100000"), open_positions=5, daily_loss_pct=Decimal("0.05"), is_risk_exempt=True
        ),
        side=OrderSide.BUY,
        entry_price=Decimal("250"),
        stop_loss=None,
    )
    assert res.passed
    # floor((100000 - 20) / (250 * 1.001)) = floor(99980 / 250.25) = 399
    assert res.approved_qty == 399
