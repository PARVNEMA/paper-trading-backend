"""Deterministic risk validator and position sizer.

Implements the V2.1 rules identically for Human and AI portfolios:
- Risk budget per trade: 0.5% of equity (including round-trip slippage & fees)
- Sizing formula:
    per_share_risk = (entry - stop) + slippage_pct * (entry + stop)
    qty = floor((risk_amt - 2 * flat_fee) / per_share_risk)
- Max single-position exposure: 35% of equity
- Max daily portfolio loss: 2% of equity (blocks new BUYs)
- Max open positions: 3
- Max new orders per day: 5
- Stop-loss required on BUY (strictly below entry)
- Affordability check: qty * est_fill + flat_fee <= available_cash
- Benchmark portfolio (``is_risk_exempt=True``) bypasses caps (still checks affordability).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import Any

from app.domains.trading.charges import ChargeCalculator, FlatCostCalculator
from app.domains.trading.models import OrderSide

_TWO_DP = Decimal("0.01")


@dataclass(frozen=True)
class RiskConfig:
    """Configurable risk guardrails loaded from competition config or settings."""

    risk_per_trade_pct: Decimal = Decimal("0.005")  # 0.5%
    max_position_exposure_pct: Decimal = Decimal("0.35")  # 35%
    max_daily_loss_pct: Decimal = Decimal("0.02")  # 2%
    max_open_positions: int = 3
    max_new_orders_per_day: int = 5


@dataclass(frozen=True)
class PortfolioRiskState:
    """Snapshot of portfolio state required for deterministic risk validation."""

    available_cash: Decimal
    total_equity: Decimal
    open_positions_count: int
    orders_today_count: int
    daily_loss_pct: Decimal  # Positive fraction when in drawdown today (e.g. 0.025 = -2.5%)
    open_symbol_quantity: int = 0
    is_risk_exempt: bool = False


@dataclass(frozen=True)
class RiskValidationResult:
    """Outcome of deterministic risk validation."""

    passed: bool
    approved_qty: int
    rejection_reason: str | None = None
    checks: dict[str, Any] = field(default_factory=dict)


class RiskValidator:
    """Pure deterministic position sizer and risk rule checker."""

    def __init__(
        self,
        config: RiskConfig | None = None,
        charge_calculator: ChargeCalculator | None = None,
    ) -> None:
        self.config = config or RiskConfig()
        self.charges: ChargeCalculator = charge_calculator or FlatCostCalculator()

    def compute_risk_sized_qty(
        self,
        *,
        total_equity: Decimal,
        entry_price: Decimal,
        stop_loss: Decimal,
    ) -> int:
        """Compute risk-based whole-share quantity using the locked V2.1 formula."""
        if entry_price <= Decimal("0") or stop_loss <= Decimal("0") or stop_loss >= entry_price:
            return 0
        risk_amt = total_equity * self.config.risk_per_trade_pct
        round_trip_fees = self.charges.flat_fee * Decimal("2")
        available_risk = risk_amt - round_trip_fees
        if available_risk <= Decimal("0"):
            return 0
        per_share_risk = (entry_price - stop_loss) + self.charges.slippage_pct * (entry_price + stop_loss)
        if per_share_risk <= Decimal("0"):
            return 0
        qty = (available_risk / per_share_risk).to_integral_value(rounding=ROUND_DOWN)
        return max(0, int(qty))

    def compute_affordable_qty(
        self,
        *,
        available_cash: Decimal,
        entry_price: Decimal,
        apply_slippage: bool = True,
    ) -> int:
        """Compute maximum whole shares affordable including slippage and flat fee."""
        if available_cash <= self.charges.flat_fee or entry_price <= Decimal("0"):
            return 0
        est_fill = entry_price * (Decimal("1") + self.charges.slippage_pct) if apply_slippage else entry_price
        if est_fill <= Decimal("0"):
            return 0
        qty = ((available_cash - self.charges.flat_fee) / est_fill).to_integral_value(rounding=ROUND_DOWN)
        return max(0, int(qty))

    def compute_exposure_capped_qty(
        self,
        *,
        total_equity: Decimal,
        entry_price: Decimal,
        apply_slippage: bool = True,
    ) -> int:
        """Compute maximum whole shares allowed under the single-position exposure cap."""
        if total_equity <= Decimal("0") or entry_price <= Decimal("0"):
            return 0
        max_notional = total_equity * self.config.max_position_exposure_pct
        est_fill = entry_price * (Decimal("1") + self.charges.slippage_pct) if apply_slippage else entry_price
        if est_fill <= Decimal("0"):
            return 0
        qty = (max_notional / est_fill).to_integral_value(rounding=ROUND_DOWN)
        return max(0, int(qty))

    def validate_order(
        self,
        *,
        state: PortfolioRiskState,
        side: OrderSide,
        entry_price: Decimal,
        stop_loss: Decimal | None = None,
        requested_qty: int | None = None,
        apply_slippage: bool = True,
    ) -> RiskValidationResult:
        """Validate a proposed BUY or SELL order and return approved whole quantity."""
        checks: dict[str, Any] = {
            "side": side.value,
            "entry_price": str(entry_price),
            "stop_loss": str(stop_loss) if stop_loss is not None else None,
            "requested_qty": requested_qty,
            "is_risk_exempt": state.is_risk_exempt,
        }

        if entry_price <= Decimal("0"):
            return RiskValidationResult(
                passed=False,
                approved_qty=0,
                rejection_reason="Entry/reference price must be positive",
                checks=checks,
            )

        if side == OrderSide.SELL:
            if state.open_symbol_quantity <= 0:
                return RiskValidationResult(
                    passed=False,
                    approved_qty=0,
                    rejection_reason="No open position available to sell",
                    checks=checks,
                )
            qty = (
                min(requested_qty, state.open_symbol_quantity)
                if requested_qty is not None
                else state.open_symbol_quantity
            )
            if qty < 1:
                return RiskValidationResult(
                    passed=False,
                    approved_qty=0,
                    rejection_reason="Sell quantity must be at least 1",
                    checks=checks,
                )
            checks["approved_qty"] = qty
            return RiskValidationResult(passed=True, approved_qty=qty, checks=checks)

        # ── BUY validation ──────────────────────────────────────────────
        affordable_qty = self.compute_affordable_qty(
            available_cash=state.available_cash,
            entry_price=entry_price,
            apply_slippage=apply_slippage,
        )
        checks["affordable_qty"] = affordable_qty

        if state.is_risk_exempt:
            qty = min(requested_qty, affordable_qty) if requested_qty is not None else affordable_qty
            if qty < 1:
                return RiskValidationResult(
                    passed=False,
                    approved_qty=0,
                    rejection_reason="Insufficient cash to buy at least 1 unit",
                    checks=checks,
                )
            checks["approved_qty"] = qty
            return RiskValidationResult(passed=True, approved_qty=qty, checks=checks)

        # Stop-loss required on BUY
        if stop_loss is None or stop_loss >= entry_price or stop_loss <= Decimal("0"):
            return RiskValidationResult(
                passed=False,
                approved_qty=0,
                rejection_reason="BUY order requires a valid stop_loss strictly below entry price",
                checks=checks,
            )

        # Daily loss cap
        if state.daily_loss_pct >= self.config.max_daily_loss_pct:
            return RiskValidationResult(
                passed=False,
                approved_qty=0,
                rejection_reason=(
                    f"Max daily loss cap reached ({state.daily_loss_pct * 100:.2f}% >= "
                    f"{self.config.max_daily_loss_pct * 100:.2f}%)"
                ),
                checks=checks,
            )

        # Max open positions (only when opening a new symbol)
        if state.open_symbol_quantity == 0 and state.open_positions_count >= self.config.max_open_positions:
            return RiskValidationResult(
                passed=False,
                approved_qty=0,
                rejection_reason=(
                    f"Max open positions reached ({state.open_positions_count}/{self.config.max_open_positions})"
                ),
                checks=checks,
            )

        # Max new orders per day
        if state.orders_today_count >= self.config.max_new_orders_per_day:
            return RiskValidationResult(
                passed=False,
                approved_qty=0,
                rejection_reason=(
                    f"Max new orders per day reached ({state.orders_today_count}/{self.config.max_new_orders_per_day})"
                ),
                checks=checks,
            )

        risk_qty = self.compute_risk_sized_qty(
            total_equity=state.total_equity,
            entry_price=entry_price,
            stop_loss=stop_loss,
        )
        exposure_qty = self.compute_exposure_capped_qty(
            total_equity=state.total_equity,
            entry_price=entry_price,
            apply_slippage=apply_slippage,
        )
        checks["risk_sized_qty"] = risk_qty
        checks["exposure_capped_qty"] = exposure_qty

        candidates = [risk_qty, exposure_qty, affordable_qty]
        if requested_qty is not None:
            candidates.append(requested_qty)
        approved_qty = min(candidates)

        if approved_qty < 1:
            return RiskValidationResult(
                passed=False,
                approved_qty=0,
                rejection_reason="Calculated quantity is 0 after risk, exposure, and affordability caps",
                checks=checks,
            )

        # Final exact affordability check
        cost = self.charges.estimate_trade_costs(
            OrderSide.BUY,
            approved_qty,
            entry_price,
            apply_slippage=apply_slippage,
        )
        if abs(cost.net_cash_impact) > state.available_cash.quantize(_TWO_DP):
            return RiskValidationResult(
                passed=False,
                approved_qty=0,
                rejection_reason="Estimated fill plus charges exceeds available cash",
                checks=checks,
            )

        checks["approved_qty"] = approved_qty
        checks["estimated_cash_required"] = str(abs(cost.net_cash_impact))
        return RiskValidationResult(passed=True, approved_qty=approved_qty, checks=checks)
