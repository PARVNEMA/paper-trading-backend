"""Conservative paper execution engine.

Implements all locked V2.1 fill rules:
- No retroactive fills: orders execute at ``T+1`` open (``MARKET_NEXT_OPEN``).
- Limit orders valid for ``T+1`` only, with NO slippage:
  - BUY: if ``open <= limit`` fill at ``open``; else if ``low <= limit`` fill at ``limit``; else EXPIRED.
  - SELL: if ``open >= limit`` fill at ``open``; else if ``high >= limit`` fill at ``limit``; else EXPIRED.
- Missing candle leaves order ``PENDING_DATA``.
- Entry gap cancellation: cancel BUY if ``open <= stop_loss`` or ``open >= target_price``.
- Stop-loss & target resolution (checked from entry candle onward):
  - Gap-through stop-loss fills at ``open`` (models overnight gap risk).
  - Gap-through target fills at ``open``.
  - Same-candle SL + target ambiguity resolves conservatively to **stop-loss first**.
- Split adjustment helper preserves total position value.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from app.domains.trading.models import OrderSide, OrderStatus, OrderType

if TYPE_CHECKING:
    from app.domains.trading.charges import ChargeCalculator, CostBreakdown

_FOUR_DP = Decimal("0.0001")


class ExitReason(StrEnum):
    """Reason for exiting an open position."""

    STOP_LOSS = "STOP_LOSS"
    STOP_LOSS_GAP = "STOP_LOSS_GAP"
    TARGET = "TARGET"
    TARGET_GAP = "TARGET_GAP"
    MANUAL_SELL = "MANUAL_SELL"
    AI_SELL = "AI_SELL"


@dataclass(frozen=True)
class SessionCandle:
    """Minimal OHLC candle input for execution simulation."""

    open_price: Decimal
    high_price: Decimal
    low_price: Decimal
    close_price: Decimal


@dataclass(frozen=True)
class OrderExecutionOutcome:
    """Result of evaluating a pending order against a session candle."""

    status: OrderStatus
    reason: str
    cost: CostBreakdown | None = None
    fill_reason: str | None = None


@dataclass(frozen=True)
class ExitTriggerOutcome:
    """Result of evaluating an open position's SL/target against a session candle."""

    triggered: bool
    exit_reason: ExitReason | None = None
    raw_exit_price: Decimal | None = None
    cost: CostBreakdown | None = None


@dataclass(frozen=True)
class SplitAdjustedPosition:
    """Position values adjusted for a stock split ratio (e.g. ``2.0`` for 2-for-1)."""

    quantity: int
    avg_entry_price: Decimal
    stop_loss: Decimal | None
    target_price: Decimal | None


class ExecutionEngine:
    """Pure, deterministic execution evaluator (zero DB or FastAPI imports)."""

    def __init__(self, charge_calculator: ChargeCalculator) -> None:
        self.charges = charge_calculator

    def evaluate_pending_order(
        self,
        *,
        side: OrderSide,
        order_type: OrderType,
        quantity: int,
        candle: SessionCandle | None,
        limit_price: Decimal | None = None,
        stop_loss: Decimal | None = None,
        target_price: Decimal | None = None,
    ) -> OrderExecutionOutcome:
        """Evaluate a pending order against its execution session candle."""
        if candle is None:
            return OrderExecutionOutcome(
                status=OrderStatus.PENDING_DATA,
                reason="Missing execution session OHLC candle",
            )

        if quantity < 1:
            return OrderExecutionOutcome(
                status=OrderStatus.CANCELLED,
                reason="Order quantity is less than 1",
            )

        if order_type == OrderType.MARKET_NEXT_OPEN:
            # Entry gap check for BUY orders
            if side == OrderSide.BUY:
                if stop_loss is not None and candle.open_price <= stop_loss:
                    return OrderExecutionOutcome(
                        status=OrderStatus.CANCELLED,
                        reason=f"Entry gapped below/at stop_loss ({candle.open_price} <= {stop_loss})",
                    )
                if target_price is not None and candle.open_price >= target_price:
                    return OrderExecutionOutcome(
                        status=OrderStatus.CANCELLED,
                        reason=f"Entry gapped above/at target ({candle.open_price} >= {target_price})",
                    )

            cost = self.charges.estimate_trade_costs(
                side=side,
                quantity=quantity,
                raw_price=candle.open_price,
                apply_slippage=True,
            )
            return OrderExecutionOutcome(
                status=OrderStatus.FILLED,
                reason="Filled at next session open with adverse slippage",
                cost=cost,
                fill_reason="NEXT_SESSION_OPEN",
            )

        # ── LIMIT order (valid T+1 only, NO slippage) ───────────────────
        if limit_price is None or limit_price <= Decimal("0"):
            return OrderExecutionOutcome(
                status=OrderStatus.REJECTED,
                reason="LIMIT order missing valid limit_price",
            )

        if side == OrderSide.BUY:
            if stop_loss is not None and candle.open_price <= stop_loss:
                return OrderExecutionOutcome(
                    status=OrderStatus.CANCELLED,
                    reason=f"Entry gapped below/at stop_loss ({candle.open_price} <= {stop_loss})",
                )
            if target_price is not None and candle.open_price >= target_price:
                return OrderExecutionOutcome(
                    status=OrderStatus.CANCELLED,
                    reason=f"Entry gapped above/at target ({candle.open_price} >= {target_price})",
                )
            if candle.open_price <= limit_price:
                raw_price = candle.open_price
            elif candle.low_price <= limit_price:
                raw_price = limit_price
            else:
                return OrderExecutionOutcome(
                    status=OrderStatus.EXPIRED,
                    reason=f"BUY limit {limit_price} not reached (low={candle.low_price})",
                )
        else:
            if candle.open_price >= limit_price:
                raw_price = candle.open_price
            elif candle.high_price >= limit_price:
                raw_price = limit_price
            else:
                return OrderExecutionOutcome(
                    status=OrderStatus.EXPIRED,
                    reason=f"SELL limit {limit_price} not reached (high={candle.high_price})",
                )

        cost = self.charges.estimate_trade_costs(
            side=side,
            quantity=quantity,
            raw_price=raw_price,
            apply_slippage=False,
        )
        return OrderExecutionOutcome(
            status=OrderStatus.FILLED,
            reason="LIMIT order filled without slippage",
            cost=cost,
            fill_reason="LIMIT_FILL",
        )

    def evaluate_position_exit(
        self,
        *,
        quantity: int,
        candle: SessionCandle,
        stop_loss: Decimal | None,
        target_price: Decimal | None,
    ) -> ExitTriggerOutcome:
        """Check stop-loss and target for a long position against ``candle``.

        Conservative precedence:
        1. Gap-through stop-loss (``open <= stop_loss``) → fill at ``open``
        2. Gap-through target (``open >= target_price``) → fill at ``open``
        3. Intraday SL hit (``low <= stop_loss``) → fill at ``stop_loss``
           (beats target if both touched in the same candle!)
        4. Intraday target hit (``high >= target_price``) → fill at ``target_price``
        """
        if quantity < 1:
            return ExitTriggerOutcome(triggered=False)

        if stop_loss is not None and candle.open_price <= stop_loss:
            cost = self.charges.estimate_trade_costs(
                side=OrderSide.SELL,
                quantity=quantity,
                raw_price=candle.open_price,
                apply_slippage=True,
            )
            return ExitTriggerOutcome(
                triggered=True,
                exit_reason=ExitReason.STOP_LOSS_GAP,
                raw_exit_price=candle.open_price,
                cost=cost,
            )

        if target_price is not None and candle.open_price >= target_price:
            cost = self.charges.estimate_trade_costs(
                side=OrderSide.SELL,
                quantity=quantity,
                raw_price=candle.open_price,
                apply_slippage=True,
            )
            return ExitTriggerOutcome(
                triggered=True,
                exit_reason=ExitReason.TARGET_GAP,
                raw_exit_price=candle.open_price,
                cost=cost,
            )

        sl_hit = stop_loss is not None and candle.low_price <= stop_loss
        target_hit = target_price is not None and candle.high_price >= target_price

        # Same-candle ambiguity resolves conservatively to SL first.
        if sl_hit and stop_loss is not None:
            cost = self.charges.estimate_trade_costs(
                side=OrderSide.SELL,
                quantity=quantity,
                raw_price=stop_loss,
                apply_slippage=True,
            )
            return ExitTriggerOutcome(
                triggered=True,
                exit_reason=ExitReason.STOP_LOSS,
                raw_exit_price=stop_loss,
                cost=cost,
            )

        if target_hit and target_price is not None:
            cost = self.charges.estimate_trade_costs(
                side=OrderSide.SELL,
                quantity=quantity,
                raw_price=target_price,
                apply_slippage=True,
            )
            return ExitTriggerOutcome(
                triggered=True,
                exit_reason=ExitReason.TARGET,
                raw_exit_price=target_price,
                cost=cost,
            )

        return ExitTriggerOutcome(triggered=False)


def apply_stock_split(
    *,
    quantity: int,
    avg_entry_price: Decimal,
    stop_loss: Decimal | None,
    target_price: Decimal | None,
    split_ratio: Decimal,
) -> SplitAdjustedPosition:
    """Adjust an open position for a stock split while preserving total value.

    Example: 2-for-1 split (``split_ratio = Decimal("2")``):
    - 10 shares @ ₹1,000 (value ₹10,000) → 20 shares @ ₹500 (value ₹10,000).
    """
    if split_ratio <= Decimal("0"):
        raise ValueError("split_ratio must be strictly positive")

    new_qty = int((Decimal(quantity) * split_ratio).to_integral_value(rounding=ROUND_HALF_UP))
    new_entry = (avg_entry_price / split_ratio).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
    new_sl = (stop_loss / split_ratio).quantize(_FOUR_DP, rounding=ROUND_HALF_UP) if stop_loss is not None else None
    new_target = (
        (target_price / split_ratio).quantize(_FOUR_DP, rounding=ROUND_HALF_UP) if target_price is not None else None
    )
    return SplitAdjustedPosition(
        quantity=new_qty,
        avg_entry_price=new_entry,
        stop_loss=new_sl,
        target_price=new_target,
    )
