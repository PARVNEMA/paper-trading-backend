"""Framework-agnostic trading orchestration service.

NO ``fastapi`` imports allowed in this module.
All multi-step database writes use ``flush()``; callers (``controller.py`` or
``ReplayRunner``) own the single atomic ``commit()`` boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from app.core.clock import Clock, SystemClock
from app.core.config import get_settings
from app.core.market_calendar import human_deadline_utc, next_trading_day
from app.domains.market_data.crud import calendar_crud, candle_crud
from app.domains.market_data.service import MarketDataService
from app.domains.trading.charges import ChargeCalculator, FlatCostCalculator
from app.domains.trading.crud import portfolio_crud, trading_crud
from app.domains.trading.exceptions import LedgerReconciliationException, PortfolioNotFoundException
from app.domains.trading.execution import ExecutionEngine, ExitReason, SessionCandle, apply_stock_split
from app.domains.trading.models import (
    DecisionAction,
    DecisionStatus,
    LedgerEntryType,
    Order,
    OrderFill,
    OrderSide,
    OrderStatus,
    OrderType,
    Portfolio,
    PortfolioOwnerType,
    PortfolioSnapshot,
    Position,
    PositionStatus,
    RiskCheck,
    Trade,
    TradingDecision,
)
from app.domains.trading.risk import PortfolioRiskState, RiskConfig, RiskValidator

if TYPE_CHECKING:
    import uuid
    from datetime import date

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.domains.competitions.models import Competition
    from app.domains.market_data.models import MarketCandle
    from app.domains.trading.schemas import DecisionSubmitRequest, OrderCreateRequest

_TWO_DP = Decimal("0.01")
_FOUR_DP = Decimal("0.0001")


@dataclass(frozen=True)
class SessionExecutionSummary:
    """Counts produced by executing one trading session."""

    orders_filled: int = 0
    orders_cancelled: int = 0
    orders_expired: int = 0
    orders_pending_data: int = 0
    stops_or_targets_triggered: int = 0
    splits_adjusted: int = 0
    snapshots_written: int = 0


def build_charge_calculator(competition: Competition) -> FlatCostCalculator:
    """Construct ``FlatCostCalculator`` from competition config or global defaults."""
    settings = get_settings()
    cfg = competition.cost_config_json or {}
    slippage = Decimal(str(cfg.get("slippage_pct", settings.DEFAULT_SLIPPAGE_PCT)))
    flat_fee = Decimal(str(cfg.get("flat_fee", settings.DEFAULT_FLAT_FEE)))
    return FlatCostCalculator(slippage_pct=slippage, flat_fee=flat_fee)


def build_risk_config(competition: Competition) -> RiskConfig:
    """Construct ``RiskConfig`` from competition config or locked V2.1 defaults."""
    cfg = competition.risk_config_json or {}
    return RiskConfig(
        risk_per_trade_pct=Decimal(str(cfg.get("risk_per_trade_pct", "0.005"))),
        max_position_exposure_pct=Decimal(str(cfg.get("max_position_exposure_pct", "0.35"))),
        max_daily_loss_pct=Decimal(str(cfg.get("max_daily_loss_pct", "0.02"))),
        max_open_positions=int(cfg.get("max_open_positions", 3)),
        max_new_orders_per_day=int(cfg.get("max_new_orders_per_day", 5)),
    )


async def ensure_competition_portfolios(
    db: AsyncSession,
    *,
    competition: Competition,
    initial_date: date,
) -> list[Portfolio]:
    """Ensure HUMAN, AI, and BENCHMARK portfolios exist with INITIAL_DEPOSIT ledger rows."""
    specs = [
        (PortfolioOwnerType.HUMAN, "Human Trader", False),
        (PortfolioOwnerType.AI, "AI Trader", False),
        (PortfolioOwnerType.BENCHMARK, "NIFTY 50 Benchmark (NIFTYBEES)", True),
    ]
    created_or_existing: list[Portfolio] = []
    for owner_type, label, is_exempt in specs:
        existing = await portfolio_crud.get_by_competition_and_owner(
            db,
            competition_id=competition.id,
            owner_type=owner_type.value,
        )
        if existing is None:
            portfolio = await portfolio_crud.create(
                db,
                competition_id=competition.id,
                owner_type=owner_type.value,
                name=label,
                starting_capital=competition.starting_capital,
                is_risk_exempt=is_exempt,
            )
            await portfolio_crud.append_ledger_entry(
                db,
                portfolio=portfolio,
                entry_type=LedgerEntryType.INITIAL_DEPOSIT.value,
                amount=competition.starting_capital,
                entry_date=initial_date,
                reference_type="competition",
                reference_id=str(competition.id),
                description=f"Initial virtual capital for {owner_type.value}",
            )
            created_or_existing.append(portfolio)
        else:
            created_or_existing.append(existing)
    return created_or_existing


async def reconcile_portfolio_cash(db: AsyncSession, portfolio: Portfolio) -> tuple[Decimal, bool]:
    """Compare cached ``current_cash`` against the immutable ledger sum."""
    ledger_sum = await portfolio_crud.get_ledger_sum(db, portfolio.id)
    cached = portfolio.current_cash.quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    return ledger_sum, ledger_sum == cached


async def compute_portfolio_equity_metrics(
    db: AsyncSession,
    *,
    portfolio: Portfolio,
    as_of_date: date | None = None,
) -> tuple[Decimal, Decimal, Decimal, Decimal, int]:
    """Return ``(positions_value, total_equity, unrealized_pnl, realized_pnl, open_count)``."""
    open_positions = await trading_crud.list_positions(db, portfolio_id=portfolio.id, status=PositionStatus.OPEN)
    positions_value = Decimal("0.00")
    unrealized_pnl = Decimal("0.00")

    for pos in open_positions:
        mark = pos.last_mark_price
        if mark is None:
            candles = await candle_crud.get_candles(db, symbol=pos.symbol, end_date=as_of_date, limit=1)
            mark = candles[-1].close_price if candles else pos.avg_entry_price
        pos_val = (mark * Decimal(pos.quantity)).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        cost_basis = (pos.avg_entry_price * Decimal(pos.quantity)).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        positions_value += pos_val
        unrealized_pnl += pos_val - cost_basis

    realized_pnl = await trading_crud.get_realized_pnl_sum(db, portfolio.id)
    total_equity = (portfolio.current_cash + positions_value).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    return positions_value, total_equity, unrealized_pnl, realized_pnl, len(open_positions)


async def build_risk_state(
    db: AsyncSession,
    *,
    portfolio: Portfolio,
    symbol: str,
    decision_date: date,
) -> PortfolioRiskState:
    """Assemble live ``PortfolioRiskState`` for deterministic validation."""
    _, total_equity, _, _, open_count = await compute_portfolio_equity_metrics(
        db,
        portfolio=portfolio,
        as_of_date=decision_date,
    )
    orders_today = await trading_crud.count_orders_for_day(
        db,
        portfolio_id=portfolio.id,
        decision_date=decision_date,
    )
    open_pos = await trading_crud.get_open_position(db, portfolio_id=portfolio.id, symbol=symbol)
    prev_snap = await trading_crud.get_latest_snapshot(db, portfolio_id=portfolio.id, before_date=decision_date)
    daily_loss_pct = Decimal("0")
    if prev_snap is not None and prev_snap.total_equity > Decimal("0") and total_equity < prev_snap.total_equity:
        daily_loss_pct = (prev_snap.total_equity - total_equity) / prev_snap.total_equity

    return PortfolioRiskState(
        available_cash=portfolio.current_cash,
        total_equity=total_equity,
        open_positions_count=open_count,
        orders_today_count=orders_today,
        daily_loss_pct=daily_loss_pct,
        open_symbol_quantity=open_pos.quantity if open_pos is not None else 0,
        is_risk_exempt=portfolio.is_risk_exempt,
    )


async def submit_decision(
    db: AsyncSession,
    *,
    competition: Competition,
    portfolio: Portfolio,
    req: DecisionSubmitRequest,
    clock: Clock | None = None,
) -> tuple[TradingDecision, Order | None, RiskCheck | None, bool]:
    """Record a decision, enforce the 09:00 IST deadline, and optionally queue an order.

    Returns ``(decision, order_or_none, risk_check_or_none, late_submission)``.
    """
    settings = get_settings()
    active_clock = clock or SystemClock()
    now_utc = active_clock.now_utc()
    holidays = await calendar_crud.get_holidays(db)

    decision_date = req.decision_date or active_clock.today_ist()
    execution_date = req.execution_date or next_trading_day(decision_date, holidays=holidays)
    deadline_utc = human_deadline_utc(
        execution_date,
        hour_ist=settings.HUMAN_DEADLINE_HOUR_IST,
        minute_ist=settings.HUMAN_DEADLINE_MINUTE_IST,
    )

    is_late = now_utc > deadline_utc
    if is_late:
        decision = TradingDecision(
            competition_id=competition.id,
            portfolio_id=portfolio.id,
            owner_type=portfolio.owner_type,
            symbol=req.symbol.upper() if req.symbol else None,
            action=DecisionAction.NO_TRADE.value,
            decision_date=decision_date,
            execution_date=execution_date,
            submitted_at_utc=now_utc,
            deadline_utc=deadline_utc,
            status=DecisionStatus.LATE_NO_TRADE.value,
            order_type=req.order_type.value,
            limit_price=req.limit_price,
            stop_loss=req.stop_loss,
            target_price=req.target_price,
            thesis=req.thesis,
            confidence=req.confidence,
            metadata_json={"original_action": req.action.value, "reason": "Submitted after 09:00 IST deadline"},
        )
        await trading_crud.create_decision(db, decision)
        return decision, None, None, True

    decision = TradingDecision(
        competition_id=competition.id,
        portfolio_id=portfolio.id,
        owner_type=portfolio.owner_type,
        symbol=req.symbol.upper() if req.symbol else None,
        action=req.action.value,
        decision_date=decision_date,
        execution_date=execution_date,
        submitted_at_utc=now_utc,
        deadline_utc=deadline_utc,
        status=DecisionStatus.SUBMITTED.value,
        order_type=req.order_type.value,
        limit_price=req.limit_price,
        stop_loss=req.stop_loss,
        target_price=req.target_price,
        thesis=req.thesis,
        confidence=req.confidence,
    )
    await trading_crud.create_decision(db, decision)

    if req.action in (DecisionAction.HOLD, DecisionAction.NO_TRADE) or not req.symbol:
        return decision, None, None, False

    symbol = req.symbol.upper()
    side = OrderSide.BUY if req.action == DecisionAction.BUY else OrderSide.SELL
    await MarketDataService().ensure_tracked_stock(db, symbol, lookback_days=30)
    ref_price = req.limit_price or req.reference_price
    if ref_price is None:
        candles = await candle_crud.get_candles(db, symbol=symbol, end_date=decision_date, limit=1)
        if not candles:
            decision.status = DecisionStatus.REJECTED.value
            decision.metadata_json = {"reason": f"No reference candle available for {symbol}"}
            db.add(decision)
            await db.flush()
            return decision, None, None, False
        ref_price = candles[-1].close_price

    order, risk_check = await queue_validated_order(
        db,
        competition=competition,
        portfolio=portfolio,
        symbol=symbol,
        side=side,
        order_type=req.order_type,
        reference_price=ref_price,
        limit_price=req.limit_price,
        stop_loss=req.stop_loss,
        target_price=req.target_price,
        requested_qty=req.quantity,
        decision_date=decision_date,
        execution_date=execution_date,
        decision_id=decision.id,
    )
    if order is None:
        decision.status = DecisionStatus.REJECTED.value
        decision.metadata_json = {"reason": risk_check.rejection_reason}
        db.add(decision)
        await db.flush()

    return decision, order, risk_check, False


async def queue_validated_order(
    db: AsyncSession,
    *,
    competition: Competition,
    portfolio: Portfolio,
    symbol: str,
    side: OrderSide,
    order_type: OrderType,
    reference_price: Decimal,
    limit_price: Decimal | None,
    stop_loss: Decimal | None,
    target_price: Decimal | None,
    requested_qty: int | None,
    decision_date: date,
    execution_date: date,
    decision_id: uuid.UUID | None = None,
) -> tuple[Order | None, RiskCheck]:
    """Run deterministic ``RiskValidator``, persist audit ``RiskCheck``, and create ``Order`` if passed."""
    charges = build_charge_calculator(competition)
    validator = RiskValidator(config=build_risk_config(competition), charge_calculator=charges)
    state = await build_risk_state(db, portfolio=portfolio, symbol=symbol, decision_date=decision_date)
    apply_slippage = order_type != OrderType.LIMIT

    result = validator.validate_order(
        state=state,
        side=side,
        entry_price=reference_price,
        stop_loss=stop_loss,
        requested_qty=requested_qty,
        apply_slippage=apply_slippage,
    )

    risk_check = RiskCheck(
        portfolio_id=portfolio.id,
        decision_id=decision_id,
        symbol=symbol.upper(),
        side=side.value,
        requested_qty=requested_qty,
        approved_qty=result.approved_qty,
        passed=result.passed,
        rejection_reason=result.rejection_reason,
        checks_json=result.checks,
    )
    await trading_crud.create_risk_check(db, risk_check)

    if not result.passed:
        return None, risk_check

    order = Order(
        competition_id=competition.id,
        portfolio_id=portfolio.id,
        decision_id=decision_id,
        symbol=symbol.upper(),
        side=side.value,
        order_type=order_type.value,
        quantity=result.approved_qty,
        limit_price=limit_price,
        stop_loss=stop_loss,
        target_price=target_price,
        decision_date=decision_date,
        execution_date=execution_date,
        status=OrderStatus.PENDING.value,
    )
    await trading_crud.create_order(db, order)
    risk_check.order_id = order.id
    db.add(risk_check)
    await db.flush()
    return order, risk_check


async def queue_order_from_request(
    db: AsyncSession,
    *,
    competition: Competition,
    portfolio: Portfolio,
    req: OrderCreateRequest,
    clock: Clock | None = None,
) -> tuple[Order | None, RiskCheck]:
    """Convenience wrapper to queue an order from ``OrderCreateRequest``."""
    active_clock = clock or SystemClock()
    holidays = await calendar_crud.get_holidays(db)
    decision_date = req.decision_date or active_clock.today_ist()
    execution_date = req.execution_date or next_trading_day(decision_date, holidays=holidays)
    return await queue_validated_order(
        db,
        competition=competition,
        portfolio=portfolio,
        symbol=req.symbol.upper(),
        side=req.side,
        order_type=req.order_type,
        reference_price=req.reference_price,
        limit_price=req.limit_price,
        stop_loss=req.stop_loss,
        target_price=req.target_price,
        requested_qty=req.quantity,
        decision_date=decision_date,
        execution_date=execution_date,
    )


async def _get_session_candle(
    db: AsyncSession,
    *,
    symbol: str,
    trade_date: date,
) -> MarketCandle | None:
    candles = await candle_crud.get_candles(
        db,
        symbol=symbol,
        start_date=trade_date,
        end_date=trade_date,
        limit=1,
    )
    return candles[0] if candles else None


async def execute_immediate_paper_order(
    db: AsyncSession,
    *,
    competition: Competition,
    portfolio_id: uuid.UUID,
    symbol: str,
    side: OrderSide,
    fill_price_ref: Decimal,
    stop_loss: Decimal | None = None,
    target_price: Decimal | None = None,
    trade_date: date,
    fill_reason: str = "AI_SCAN_IMMEDIATE",
    apply_slippage: bool = True,
) -> dict[str, object]:
    """Validate and immediately fill a paper BUY or SELL order against the live ledger.

    Uses ``SELECT ... FOR UPDATE`` + ``RiskValidator`` + immutable append-only ledger.
    Flushes only; caller owns ``db.commit()``.
    """
    normalized_symbol = symbol.strip().upper()
    portfolio = await portfolio_crud.get_for_update(db, portfolio_id)
    if portfolio is None:
        raise PortfolioNotFoundException(str(portfolio_id))

    risk_cfg = build_risk_config(competition)
    charges = build_charge_calculator(competition)
    validator = RiskValidator(config=risk_cfg, charge_calculator=charges)
    state = await build_risk_state(
        db,
        portfolio=portfolio,
        symbol=normalized_symbol,
        decision_date=trade_date,
    )

    if side == OrderSide.SELL and state.open_symbol_quantity <= 0:
        return {
            "symbol": normalized_symbol,
            "side": side.value,
            "status": "SKIPPED",
            "order_id": None,
            "approved_qty": 0,
            "fill_price": None,
            "gross_value": None,
            "fee_amount": None,
            "net_cash_impact": None,
            "cash_after": str(portfolio.current_cash),
            "realized_pnl": None,
            "rejection_reason": "No open position held to sell",
        }

    result = validator.validate_order(
        state=state,
        side=side,
        entry_price=fill_price_ref,
        stop_loss=stop_loss,
        requested_qty=None,
        apply_slippage=apply_slippage,
    )

    order = Order(
        competition_id=competition.id,
        portfolio_id=portfolio.id,
        symbol=normalized_symbol,
        side=side.value,
        order_type=OrderType.MARKET_NEXT_OPEN.value,
        quantity=result.approved_qty,
        stop_loss=stop_loss,
        target_price=target_price,
        decision_date=trade_date,
        execution_date=trade_date,
        status=OrderStatus.FILLED.value if result.passed and result.approved_qty > 0 else OrderStatus.REJECTED.value,
        status_reason=None if result.passed and result.approved_qty > 0 else result.rejection_reason,
    )
    await trading_crud.create_order(db, order)

    risk_check = RiskCheck(
        portfolio_id=portfolio.id,
        order_id=order.id,
        symbol=normalized_symbol,
        side=side.value,
        passed=result.passed and result.approved_qty > 0,
        approved_qty=result.approved_qty,
        rejection_reason=result.rejection_reason,
        checks_json=result.checks,
    )
    await trading_crud.create_risk_check(db, risk_check)

    if not result.passed or result.approved_qty <= 0:
        return {
            "symbol": normalized_symbol,
            "side": side.value,
            "status": OrderStatus.REJECTED.value,
            "order_id": str(order.id),
            "approved_qty": 0,
            "fill_price": None,
            "gross_value": None,
            "fee_amount": None,
            "net_cash_impact": None,
            "cash_after": str(portfolio.current_cash),
            "realized_pnl": None,
            "rejection_reason": result.rejection_reason or "Risk validation rejected order",
        }

    cost = charges.estimate_trade_costs(
        side,
        result.approved_qty,
        fill_price_ref,
        apply_slippage=apply_slippage,
    )
    realized_pnl: str | None = None

    if side == OrderSide.BUY:
        await _settle_buy_fill(
            db,
            portfolio=portfolio,
            order=order,
            quantity=result.approved_qty,
            raw_price=cost.raw_price,
            fill_price=cost.fill_price,
            slippage_amount=cost.slippage_amount,
            fee_amount=cost.fee_amount,
            gross_value=cost.gross_value,
            net_cash_impact=cost.net_cash_impact,
            fill_date=trade_date,
            fill_reason=fill_reason,
        )
    else:
        open_pos = await trading_crud.get_open_position(db, portfolio_id=portfolio.id, symbol=normalized_symbol)
        if open_pos is None or open_pos.quantity < 1:
            order.status = OrderStatus.CANCELLED.value
            order.status_reason = "No open position available at fill"
            db.add(order)
            await db.flush()
            return {
                "symbol": normalized_symbol,
                "side": side.value,
                "status": "SKIPPED",
                "order_id": str(order.id),
                "approved_qty": 0,
                "fill_price": None,
                "gross_value": None,
                "fee_amount": None,
                "net_cash_impact": None,
                "cash_after": str(portfolio.current_cash),
                "realized_pnl": None,
                "rejection_reason": "No open position held to sell",
            }
        sell_qty = min(result.approved_qty, open_pos.quantity)
        trade = await _settle_sell_fill(
            db,
            portfolio=portfolio,
            position=open_pos,
            order_id=order.id,
            quantity=sell_qty,
            raw_price=cost.raw_price,
            fill_price=cost.fill_price,
            slippage_amount=cost.slippage_amount,
            fee_amount=cost.fee_amount,
            gross_value=cost.gross_value,
            net_cash_impact=cost.net_cash_impact,
            fill_date=trade_date,
            fill_reason=fill_reason,
            exit_reason=ExitReason.MANUAL_SELL.value,
        )
        realized_pnl = str(trade.net_pnl)

    await db.flush()
    return {
        "symbol": normalized_symbol,
        "side": side.value,
        "status": OrderStatus.FILLED.value,
        "order_id": str(order.id),
        "approved_qty": result.approved_qty,
        "fill_price": str(cost.fill_price),
        "gross_value": str(cost.gross_value),
        "fee_amount": str(cost.fee_amount),
        "net_cash_impact": str(cost.net_cash_impact),
        "cash_after": str(portfolio.current_cash),
        "realized_pnl": realized_pnl,
        "rejection_reason": None,
    }


async def _settle_buy_fill(
    db: AsyncSession,
    *,
    portfolio: Portfolio,
    order: Order,
    quantity: int,
    raw_price: Decimal,
    fill_price: Decimal,
    slippage_amount: Decimal,
    fee_amount: Decimal,
    gross_value: Decimal,
    net_cash_impact: Decimal,
    fill_date: date,
    fill_reason: str,
) -> OrderFill:
    fill = OrderFill(
        order_id=order.id,
        portfolio_id=portfolio.id,
        symbol=order.symbol,
        side=OrderSide.BUY.value,
        quantity=quantity,
        raw_price=raw_price,
        fill_price=fill_price,
        slippage_amount=slippage_amount,
        fee_amount=fee_amount,
        gross_value=gross_value,
        net_cash_impact=net_cash_impact,
        fill_date=fill_date,
        fill_reason=fill_reason,
    )
    await trading_crud.create_fill(db, fill)

    await portfolio_crud.append_ledger_entry(
        db,
        portfolio=portfolio,
        entry_type=LedgerEntryType.BUY_DEBIT.value,
        amount=-gross_value,
        entry_date=fill_date,
        reference_type="order_fill",
        reference_id=str(fill.id),
        description=f"BUY {quantity} {order.symbol} @ {fill_price}",
    )
    if fee_amount > Decimal("0"):
        await portfolio_crud.append_ledger_entry(
            db,
            portfolio=portfolio,
            entry_type=LedgerEntryType.CHARGE_DEBIT.value,
            amount=-fee_amount,
            entry_date=fill_date,
            reference_type="order_fill",
            reference_id=str(fill.id),
            description=f"Flat fee for BUY {order.symbol}",
        )

    existing = await trading_crud.get_open_position(db, portfolio_id=portfolio.id, symbol=order.symbol)
    if existing is None:
        pos = Position(
            portfolio_id=portfolio.id,
            symbol=order.symbol,
            quantity=quantity,
            avg_entry_price=fill_price,
            entry_date=fill_date,
            stop_loss=order.stop_loss,
            target_price=order.target_price,
            entry_charges=fee_amount,
            last_mark_price=raw_price,
            status=PositionStatus.OPEN.value,
        )
        await trading_crud.create_position(db, pos)
    else:
        total_qty = existing.quantity + quantity
        weighted_cost = existing.avg_entry_price * Decimal(existing.quantity) + fill_price * Decimal(quantity)
        existing.avg_entry_price = (weighted_cost / Decimal(total_qty)).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
        existing.quantity = total_qty
        existing.entry_charges = (existing.entry_charges + fee_amount).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        if order.stop_loss is not None:
            existing.stop_loss = order.stop_loss
        if order.target_price is not None:
            existing.target_price = order.target_price
        existing.last_mark_price = raw_price
        db.add(existing)
        await db.flush()

    return fill


async def _settle_sell_fill(
    db: AsyncSession,
    *,
    portfolio: Portfolio,
    position: Position,
    order_id: uuid.UUID | None,
    quantity: int,
    raw_price: Decimal,
    fill_price: Decimal,
    slippage_amount: Decimal,
    fee_amount: Decimal,
    gross_value: Decimal,
    net_cash_impact: Decimal,
    fill_date: date,
    fill_reason: str,
    exit_reason: str,
) -> Trade:
    if order_id is not None:
        fill = OrderFill(
            order_id=order_id,
            portfolio_id=portfolio.id,
            symbol=position.symbol,
            side=OrderSide.SELL.value,
            quantity=quantity,
            raw_price=raw_price,
            fill_price=fill_price,
            slippage_amount=slippage_amount,
            fee_amount=fee_amount,
            gross_value=gross_value,
            net_cash_impact=net_cash_impact,
            fill_date=fill_date,
            fill_reason=fill_reason,
        )
        await trading_crud.create_fill(db, fill)
        ref_id = str(fill.id)
    else:
        ref_id = str(position.id)

    await portfolio_crud.append_ledger_entry(
        db,
        portfolio=portfolio,
        entry_type=LedgerEntryType.SELL_CREDIT.value,
        amount=gross_value,
        entry_date=fill_date,
        reference_type="exit",
        reference_id=ref_id,
        description=f"SELL {quantity} {position.symbol} @ {fill_price} ({exit_reason})",
    )
    if fee_amount > Decimal("0"):
        await portfolio_crud.append_ledger_entry(
            db,
            portfolio=portfolio,
            entry_type=LedgerEntryType.CHARGE_DEBIT.value,
            amount=-fee_amount,
            entry_date=fill_date,
            reference_type="exit",
            reference_id=ref_id,
            description=f"Flat fee for SELL {position.symbol}",
        )

    # Allocate entry charges proportionally if partial close
    ratio = Decimal(quantity) / Decimal(position.quantity)
    alloc_entry_fee = (position.entry_charges * ratio).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    total_charges = (alloc_entry_fee + fee_amount).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    gross_pnl = ((fill_price - position.avg_entry_price) * Decimal(quantity)).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    net_pnl = (gross_pnl - total_charges).quantize(_TWO_DP, rounding=ROUND_HALF_UP)

    trade = Trade(
        portfolio_id=portfolio.id,
        position_id=position.id,
        symbol=position.symbol,
        quantity=quantity,
        entry_date=position.entry_date,
        exit_date=fill_date,
        entry_price=position.avg_entry_price,
        exit_price=fill_price,
        gross_pnl=gross_pnl,
        total_charges=total_charges,
        net_pnl=net_pnl,
        exit_reason=exit_reason,
    )
    await trading_crud.create_trade(db, trade)

    if quantity >= position.quantity:
        position.quantity = 0
        position.status = PositionStatus.CLOSED.value
        position.closed_at_date = fill_date
        position.entry_charges = Decimal("0.00")
    else:
        position.quantity -= quantity
        position.entry_charges = (position.entry_charges - alloc_entry_fee).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    db.add(position)
    await db.flush()
    return trade


async def process_session_for_competition(
    db: AsyncSession,
    *,
    competition: Competition,
    trade_date: date,
) -> SessionExecutionSummary:
    """Execute one chronological trading day for all portfolios in ``competition``."""
    charges: ChargeCalculator = build_charge_calculator(competition)
    engine = ExecutionEngine(charge_calculator=charges)
    validator = RiskValidator(config=build_risk_config(competition), charge_calculator=charges)
    portfolios = await portfolio_crud.list_by_competition(db, competition_id=competition.id)
    portfolio_map: dict[uuid.UUID, Portfolio] = {}
    for p in portfolios:
        locked = await portfolio_crud.get_for_update(db, p.id)
        if locked is None:
            raise PortfolioNotFoundException(f"Portfolio {p.id} disappeared during session")
        portfolio_map[p.id] = locked

    orders_filled = 0
    orders_cancelled = 0
    orders_expired = 0
    orders_pending_data = 0
    stops_or_targets = 0
    splits_adjusted = 0

    # 1. Apply any stock splits on existing open positions BEFORE order/exit evaluation
    for portfolio in portfolio_map.values():
        open_positions = await trading_crud.list_positions(db, portfolio_id=portfolio.id, status=PositionStatus.OPEN)
        for pos in open_positions:
            candle_row = await _get_session_candle(db, symbol=pos.symbol, trade_date=trade_date)
            if (
                candle_row is not None
                and candle_row.stock_splits > Decimal("0")
                and candle_row.stock_splits != Decimal("1")
            ):
                adjusted = apply_stock_split(
                    quantity=pos.quantity,
                    avg_entry_price=pos.avg_entry_price,
                    stop_loss=pos.stop_loss,
                    target_price=pos.target_price,
                    split_ratio=candle_row.stock_splits,
                )
                pos.quantity = adjusted.quantity
                pos.avg_entry_price = adjusted.avg_entry_price
                pos.stop_loss = adjusted.stop_loss
                pos.target_price = adjusted.target_price
                db.add(pos)
                await db.flush()
                splits_adjusted += 1

    # 2. Evaluate pending orders queued for <= trade_date
    pending_orders = await trading_crud.get_executable_orders(
        db,
        competition_id=competition.id,
        trade_date=trade_date,
    )
    for order in pending_orders:
        portfolio = portfolio_map[order.portfolio_id]
        candle_row = await _get_session_candle(db, symbol=order.symbol, trade_date=trade_date)
        session_candle = (
            SessionCandle(
                open_price=candle_row.open_price,
                high_price=candle_row.high_price,
                low_price=candle_row.low_price,
                close_price=candle_row.close_price,
            )
            if candle_row is not None
            else None
        )
        side = OrderSide(order.side)
        order_type = OrderType(order.order_type)

        # At fill time, recompute qty using actual open price for BUY and use the smaller qty.
        exec_qty = order.quantity
        if (
            session_candle is not None
            and side == OrderSide.BUY
            and order_type == OrderType.MARKET_NEXT_OPEN
            and not portfolio.is_risk_exempt
            and order.stop_loss is not None
        ):
            _, total_equity, _, _, _ = await compute_portfolio_equity_metrics(
                db,
                portfolio=portfolio,
                as_of_date=trade_date,
            )
            recalc_risk = validator.compute_risk_sized_qty(
                total_equity=total_equity,
                entry_price=session_candle.open_price,
                stop_loss=order.stop_loss,
            )
            recalc_aff = validator.compute_affordable_qty(
                available_cash=portfolio.current_cash,
                entry_price=session_candle.open_price,
                apply_slippage=True,
            )
            exec_qty = min(order.quantity, recalc_risk, recalc_aff)
        elif session_candle is not None and side == OrderSide.BUY:
            recalc_aff = validator.compute_affordable_qty(
                available_cash=portfolio.current_cash,
                entry_price=session_candle.open_price,
                apply_slippage=order_type != OrderType.LIMIT,
            )
            exec_qty = min(order.quantity, recalc_aff)

        outcome = engine.evaluate_pending_order(
            side=side,
            order_type=order_type,
            quantity=exec_qty,
            candle=session_candle,
            limit_price=order.limit_price,
            stop_loss=order.stop_loss,
            target_price=order.target_price,
        )

        order.status = outcome.status.value
        order.status_reason = outcome.reason
        if outcome.status == OrderStatus.PENDING_DATA:
            orders_pending_data += 1
            db.add(order)
            await db.flush()
            continue
        if outcome.status == OrderStatus.CANCELLED:
            orders_cancelled += 1
            db.add(order)
            await db.flush()
            continue
        if outcome.status == OrderStatus.EXPIRED:
            orders_expired += 1
            db.add(order)
            await db.flush()
            continue
        if outcome.status == OrderStatus.FILLED and outcome.cost is not None:
            order.quantity = exec_qty
            db.add(order)
            if side == OrderSide.BUY:
                await _settle_buy_fill(
                    db,
                    portfolio=portfolio,
                    order=order,
                    quantity=exec_qty,
                    raw_price=outcome.cost.raw_price,
                    fill_price=outcome.cost.fill_price,
                    slippage_amount=outcome.cost.slippage_amount,
                    fee_amount=outcome.cost.fee_amount,
                    gross_value=outcome.cost.gross_value,
                    net_cash_impact=outcome.cost.net_cash_impact,
                    fill_date=trade_date,
                    fill_reason=outcome.fill_reason or "NEXT_SESSION_OPEN",
                )
            else:
                open_pos = await trading_crud.get_open_position(db, portfolio_id=portfolio.id, symbol=order.symbol)
                if open_pos is None or open_pos.quantity < 1:
                    order.status = OrderStatus.CANCELLED.value
                    order.status_reason = "No open position available at execution"
                    orders_cancelled += 1
                    db.add(order)
                    await db.flush()
                    continue
                sell_qty = min(exec_qty, open_pos.quantity)
                await _settle_sell_fill(
                    db,
                    portfolio=portfolio,
                    position=open_pos,
                    order_id=order.id,
                    quantity=sell_qty,
                    raw_price=outcome.cost.raw_price,
                    fill_price=outcome.cost.fill_price,
                    slippage_amount=outcome.cost.slippage_amount,
                    fee_amount=outcome.cost.fee_amount,
                    gross_value=outcome.cost.gross_value,
                    net_cash_impact=outcome.cost.net_cash_impact,
                    fill_date=trade_date,
                    fill_reason=outcome.fill_reason or "NEXT_SESSION_OPEN",
                    exit_reason=ExitReason.MANUAL_SELL.value,
                )
            orders_filled += 1
            await db.flush()

    # 3. Evaluate SL / target on ALL open positions (including newly opened today)
    for portfolio in portfolio_map.values():
        open_positions = await trading_crud.list_positions(db, portfolio_id=portfolio.id, status=PositionStatus.OPEN)
        for pos in open_positions:
            candle_row = await _get_session_candle(db, symbol=pos.symbol, trade_date=trade_date)
            if candle_row is None:
                continue
            session_candle = SessionCandle(
                open_price=candle_row.open_price,
                high_price=candle_row.high_price,
                low_price=candle_row.low_price,
                close_price=candle_row.close_price,
            )
            exit_outcome = engine.evaluate_position_exit(
                quantity=pos.quantity,
                candle=session_candle,
                stop_loss=pos.stop_loss,
                target_price=pos.target_price,
            )
            if exit_outcome.triggered and exit_outcome.cost is not None and exit_outcome.exit_reason is not None:
                await _settle_sell_fill(
                    db,
                    portfolio=portfolio,
                    position=pos,
                    order_id=None,
                    quantity=pos.quantity,
                    raw_price=exit_outcome.cost.raw_price,
                    fill_price=exit_outcome.cost.fill_price,
                    slippage_amount=exit_outcome.cost.slippage_amount,
                    fee_amount=exit_outcome.cost.fee_amount,
                    gross_value=exit_outcome.cost.gross_value,
                    net_cash_impact=exit_outcome.cost.net_cash_impact,
                    fill_date=trade_date,
                    fill_reason=exit_outcome.exit_reason.value,
                    exit_reason=exit_outcome.exit_reason.value,
                )
                stops_or_targets += 1
            else:
                pos.last_mark_price = candle_row.close_price
                db.add(pos)
                await db.flush()

    # 4. Reconcile ledger & write daily PortfolioSnapshot for every portfolio
    snapshots_written = 0
    for portfolio in portfolio_map.values():
        ledger_sum, reconciled = await reconcile_portfolio_cash(db, portfolio)
        if not reconciled:
            raise LedgerReconciliationException(
                f"Portfolio {portfolio.id} cached cash {portfolio.current_cash} != ledger sum {ledger_sum}"
            )
        positions_value, total_equity, unrealized_pnl, realized_pnl, open_count = (
            await compute_portfolio_equity_metrics(db, portfolio=portfolio, as_of_date=trade_date)
        )
        prev_snap = await trading_crud.get_latest_snapshot(db, portfolio_id=portfolio.id, before_date=trade_date)
        prev_equity = prev_snap.total_equity if prev_snap is not None else portfolio.starting_capital
        daily_pnl = (total_equity - prev_equity).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        daily_return_pct = (
            ((daily_pnl / prev_equity) * Decimal("100")).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
            if prev_equity > Decimal("0")
            else Decimal("0.0000")
        )
        peak_equity = max(
            await trading_crud.get_peak_equity(db, portfolio_id=portfolio.id), total_equity, portfolio.starting_capital
        )
        drawdown_pct = (
            (((total_equity - peak_equity) / peak_equity) * Decimal("100")).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
            if peak_equity > Decimal("0")
            else Decimal("0.0000")
        )

        existing_snap = await trading_crud.get_snapshot_by_date(
            db,
            portfolio_id=portfolio.id,
            snapshot_date=trade_date,
        )
        if existing_snap is None:
            snap = PortfolioSnapshot(
                portfolio_id=portfolio.id,
                snapshot_date=trade_date,
                cash_balance=portfolio.current_cash,
                positions_value=positions_value,
                total_equity=total_equity,
                unrealized_pnl=unrealized_pnl,
                realized_pnl=realized_pnl,
                daily_pnl=daily_pnl,
                daily_return_pct=daily_return_pct,
                drawdown_pct=drawdown_pct,
                open_positions_count=open_count,
            )
            db.add(snap)
        else:
            existing_snap.cash_balance = portfolio.current_cash
            existing_snap.positions_value = positions_value
            existing_snap.total_equity = total_equity
            existing_snap.unrealized_pnl = unrealized_pnl
            existing_snap.realized_pnl = realized_pnl
            existing_snap.daily_pnl = daily_pnl
            existing_snap.daily_return_pct = daily_return_pct
            existing_snap.drawdown_pct = drawdown_pct
            existing_snap.open_positions_count = open_count
            db.add(existing_snap)
        await db.flush()
        snapshots_written += 1

    return SessionExecutionSummary(
        orders_filled=orders_filled,
        orders_cancelled=orders_cancelled,
        orders_expired=orders_expired,
        orders_pending_data=orders_pending_data,
        stops_or_targets_triggered=stops_or_targets,
        splits_adjusted=splits_adjusted,
        snapshots_written=snapshots_written,
    )
