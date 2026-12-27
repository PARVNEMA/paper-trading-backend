"""Unit tests for conservative ExecutionEngine and split adjustment."""

from __future__ import annotations

from decimal import Decimal

from app.domains.trading.charges import FlatCostCalculator
from app.domains.trading.execution import ExecutionEngine, ExitReason, SessionCandle, apply_stock_split
from app.domains.trading.models import OrderSide, OrderStatus, OrderType


def _engine() -> ExecutionEngine:
    return ExecutionEngine(FlatCostCalculator(Decimal("0.001"), Decimal("20.00")))


def test_missing_candle_leaves_order_pending_data() -> None:
    outcome = _engine().evaluate_pending_order(
        side=OrderSide.BUY,
        order_type=OrderType.MARKET_NEXT_OPEN,
        quantity=5,
        candle=None,
        stop_loss=Decimal("95"),
        target_price=Decimal("110"),
    )
    assert outcome.status == OrderStatus.PENDING_DATA
    assert outcome.cost is None


def test_buy_gapping_past_sl_or_target_is_cancelled() -> None:
    eng = _engine()
    gap_down = SessionCandle(Decimal("94"), Decimal("98"), Decimal("93"), Decimal("97"))
    res_sl = eng.evaluate_pending_order(
        side=OrderSide.BUY,
        order_type=OrderType.MARKET_NEXT_OPEN,
        quantity=5,
        candle=gap_down,
        stop_loss=Decimal("95"),
        target_price=Decimal("110"),
    )
    assert res_sl.status == OrderStatus.CANCELLED

    gap_up = SessionCandle(Decimal("112"), Decimal("115"), Decimal("111"), Decimal("114"))
    res_tgt = eng.evaluate_pending_order(
        side=OrderSide.BUY,
        order_type=OrderType.MARKET_NEXT_OPEN,
        quantity=5,
        candle=gap_up,
        stop_loss=Decimal("95"),
        target_price=Decimal("110"),
    )
    assert res_tgt.status == OrderStatus.CANCELLED


def test_limit_order_fill_and_expiry_no_slippage() -> None:
    eng = _engine()
    candle_touch = SessionCandle(Decimal("102"), Decimal("104"), Decimal("99"), Decimal("101"))
    filled = eng.evaluate_pending_order(
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        quantity=10,
        candle=candle_touch,
        limit_price=Decimal("100"),
        stop_loss=Decimal("95"),
    )
    assert filled.status == OrderStatus.FILLED
    assert filled.cost is not None
    assert filled.cost.fill_price == Decimal("100.0000")
    assert filled.cost.slippage_amount == Decimal("0.00")

    candle_miss = SessionCandle(Decimal("105"), Decimal("108"), Decimal("102"), Decimal("106"))
    expired = eng.evaluate_pending_order(
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        quantity=10,
        candle=candle_miss,
        limit_price=Decimal("100"),
        stop_loss=Decimal("95"),
    )
    assert expired.status == OrderStatus.EXPIRED


def test_gap_through_stop_loss_fills_at_open() -> None:
    candle = SessionCandle(Decimal("88"), Decimal("92"), Decimal("87"), Decimal("91"))
    exit_out = _engine().evaluate_position_exit(
        quantity=10,
        candle=candle,
        stop_loss=Decimal("95"),
        target_price=Decimal("110"),
    )
    assert exit_out.triggered
    assert exit_out.exit_reason == ExitReason.STOP_LOSS_GAP
    assert exit_out.raw_exit_price == Decimal("88")


def test_same_candle_sl_and_target_resolves_to_sl_first() -> None:
    candle = SessionCandle(Decimal("100"), Decimal("115"), Decimal("90"), Decimal("112"))
    exit_out = _engine().evaluate_position_exit(
        quantity=10,
        candle=candle,
        stop_loss=Decimal("95"),
        target_price=Decimal("110"),
    )
    assert exit_out.triggered
    assert exit_out.exit_reason == ExitReason.STOP_LOSS
    assert exit_out.raw_exit_price == Decimal("95")


def test_split_adjustment_preserves_position_value() -> None:
    adjusted = apply_stock_split(
        quantity=10,
        avg_entry_price=Decimal("1000.0000"),
        stop_loss=Decimal("950.0000"),
        target_price=Decimal("1100.0000"),
        split_ratio=Decimal("2"),
    )
    assert adjusted.quantity == 20
    assert adjusted.avg_entry_price == Decimal("500.0000")
    assert adjusted.stop_loss == Decimal("475.0000")
    assert adjusted.target_price == Decimal("550.0000")
    assert Decimal(adjusted.quantity) * adjusted.avg_entry_price == Decimal("10000.0000")
