"""Controller orchestrating trading operations and atomic commit boundaries."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.clock import Clock, SystemClock
from app.domains.competitions.crud import competition_crud
from app.domains.competitions.exceptions import CompetitionNotFoundException
from app.domains.trading import service
from app.domains.trading.crud import portfolio_crud, trading_crud
from app.domains.trading.exceptions import (
    InvalidOrderStateException,
    OrderNotFoundException,
    PortfolioNotFoundException,
)
from app.domains.trading.models import OrderStatus, PortfolioOwnerType, PositionStatus
from app.domains.trading.schemas import (
    DecisionResponse,
    DecisionSubmitRequest,
    DecisionSubmitResponse,
    LedgerEntryResponse,
    LedgerListResponse,
    OrderCreateRequest,
    OrderResponse,
    PortfolioInitResponse,
    PortfolioResponse,
    PortfolioSnapshotResponse,
    PortfolioSummaryResponse,
    PositionResponse,
    ProcessSessionRequest,
    ProcessSessionResponse,
    RiskCheckResponse,
    TradeResponse,
)

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession


class TradingController:
    """Thin orchestration layer owning transaction commits for trading routes."""

    async def init_portfolios(
        self,
        db: AsyncSession,
        *,
        competition_id: uuid.UUID,
        clock: Clock | None = None,
    ) -> PortfolioInitResponse:
        comp = await competition_crud.get(db, competition_id)
        if comp is None:
            raise CompetitionNotFoundException(f"Competition {competition_id} not found")
        active_clock = clock or SystemClock()
        portfolios = await service.ensure_competition_portfolios(
            db,
            competition=comp,
            initial_date=active_clock.today_ist(),
        )
        await db.commit()
        for p in portfolios:
            await db.refresh(p)
        return PortfolioInitResponse(
            competition_id=comp.id,
            portfolios=[PortfolioResponse.model_validate(p) for p in portfolios],
        )

    async def list_portfolios(
        self,
        db: AsyncSession,
        *,
        competition_id: uuid.UUID,
    ) -> tuple[list[PortfolioResponse], int]:
        items = await portfolio_crud.list_by_competition(db, competition_id=competition_id)
        return [PortfolioResponse.model_validate(p) for p in items], len(items)

    async def get_portfolio_summary(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
    ) -> PortfolioSummaryResponse:
        portfolio = await portfolio_crud.get(db, portfolio_id)
        if portfolio is None:
            raise PortfolioNotFoundException(f"Portfolio {portfolio_id} not found")
        positions_value, total_equity, unrealized_pnl, realized_pnl, open_count = (
            await service.compute_portfolio_equity_metrics(db, portfolio=portfolio)
        )
        ledger_sum, reconciled = await service.reconcile_portfolio_cash(db, portfolio)
        return PortfolioSummaryResponse(
            portfolio=PortfolioResponse.model_validate(portfolio),
            positions_value=positions_value,
            total_equity=total_equity,
            unrealized_pnl=unrealized_pnl,
            realized_pnl=realized_pnl,
            ledger_sum=ledger_sum,
            ledger_reconciled=reconciled,
            open_positions_count=open_count,
        )

    async def list_ledger(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
        skip: int = 0,
        limit: int = 50,
    ) -> LedgerListResponse:
        portfolio = await portfolio_crud.get(db, portfolio_id)
        if portfolio is None:
            raise PortfolioNotFoundException(f"Portfolio {portfolio_id} not found")
        items, total = await portfolio_crud.list_ledger(db, portfolio_id=portfolio_id, skip=skip, limit=limit)
        ledger_sum, reconciled = await service.reconcile_portfolio_cash(db, portfolio)
        return LedgerListResponse(
            items=[LedgerEntryResponse.model_validate(e) for e in items],
            total=total,
            ledger_sum=ledger_sum,
            reconciled=reconciled,
        )

    async def list_positions(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
        status: PositionStatus | None = None,
    ) -> tuple[list[PositionResponse], int]:
        portfolio = await portfolio_crud.get(db, portfolio_id)
        if portfolio is None:
            raise PortfolioNotFoundException(f"Portfolio {portfolio_id} not found")
        items = await trading_crud.list_positions(db, portfolio_id=portfolio_id, status=status)
        return [PositionResponse.model_validate(p) for p in items], len(items)

    async def list_trades(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[TradeResponse], int]:
        portfolio = await portfolio_crud.get(db, portfolio_id)
        if portfolio is None:
            raise PortfolioNotFoundException(f"Portfolio {portfolio_id} not found")
        items, total = await trading_crud.list_trades(db, portfolio_id=portfolio_id, skip=skip, limit=limit)
        return [TradeResponse.model_validate(t) for t in items], total

    async def list_snapshots(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
    ) -> tuple[list[PortfolioSnapshotResponse], int]:
        portfolio = await portfolio_crud.get(db, portfolio_id)
        if portfolio is None:
            raise PortfolioNotFoundException(f"Portfolio {portfolio_id} not found")
        items = await trading_crud.list_snapshots(db, portfolio_id=portfolio_id)
        return [PortfolioSnapshotResponse.model_validate(s) for s in items], len(items)

    async def submit_human_decision(
        self,
        db: AsyncSession,
        *,
        req: DecisionSubmitRequest,
        clock: Clock | None = None,
    ) -> DecisionSubmitResponse:
        comp = await competition_crud.get(db, req.competition_id)
        if comp is None:
            raise CompetitionNotFoundException(f"Competition {req.competition_id} not found")

        active_clock = clock or SystemClock()
        await service.ensure_competition_portfolios(db, competition=comp, initial_date=active_clock.today_ist())
        portfolio = await portfolio_crud.get_by_competition_and_owner(
            db,
            competition_id=comp.id,
            owner_type=PortfolioOwnerType.HUMAN.value,
        )
        if portfolio is None:
            raise PortfolioNotFoundException("Human portfolio could not be initialized")

        decision, order, risk_check, is_late = await service.submit_decision(
            db,
            competition=comp,
            portfolio=portfolio,
            req=req,
            clock=active_clock,
        )
        await db.commit()

        if is_late:
            message = "Submission received after 09:00 IST deadline; recorded as NO_TRADE."
        elif order is not None:
            message = f"Decision submitted and order queued for {decision.execution_date}."
        elif risk_check is not None and not risk_check.passed:
            message = f"Decision rejected by risk validator: {risk_check.rejection_reason}"
        else:
            message = "Decision recorded with no order queued."

        return DecisionSubmitResponse(
            decision=DecisionResponse.model_validate(decision),
            order=OrderResponse.model_validate(order) if order is not None else None,
            risk_check=RiskCheckResponse.model_validate(risk_check) if risk_check is not None else None,
            late_submission=is_late,
            message=message,
        )

    async def list_decisions(
        self,
        db: AsyncSession,
        *,
        competition_id: uuid.UUID,
        portfolio_id: uuid.UUID | None = None,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[DecisionResponse], int]:
        items, total = await trading_crud.list_decisions(
            db,
            competition_id=competition_id,
            portfolio_id=portfolio_id,
            skip=skip,
            limit=limit,
        )
        return [DecisionResponse.model_validate(d) for d in items], total

    async def create_order(
        self,
        db: AsyncSession,
        *,
        req: OrderCreateRequest,
        clock: Clock | None = None,
    ) -> OrderResponse:
        portfolio = await portfolio_crud.get(db, req.portfolio_id)
        if portfolio is None:
            raise PortfolioNotFoundException(f"Portfolio {req.portfolio_id} not found")
        comp = await competition_crud.get(db, portfolio.competition_id)
        if comp is None:
            raise CompetitionNotFoundException(f"Competition {portfolio.competition_id} not found")
        order, risk_check = await service.queue_order_from_request(
            db,
            competition=comp,
            portfolio=portfolio,
            req=req,
            clock=clock,
        )
        await db.commit()
        if order is None:
            from app.domains.trading.exceptions import RiskCheckRejectedException

            raise RiskCheckRejectedException(risk_check.rejection_reason or "Order rejected by risk validator")
        return OrderResponse.model_validate(order)

    async def list_orders(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID | None = None,
        competition_id: uuid.UUID | None = None,
        status: OrderStatus | None = None,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[OrderResponse], int]:
        items, total = await trading_crud.list_orders(
            db,
            portfolio_id=portfolio_id,
            competition_id=competition_id,
            status=status,
            skip=skip,
            limit=limit,
        )
        return [OrderResponse.model_validate(o) for o in items], total

    async def cancel_order(self, db: AsyncSession, *, order_id: uuid.UUID) -> OrderResponse:
        order = await trading_crud.get_order(db, order_id)
        if order is None:
            raise OrderNotFoundException(f"Order {order_id} not found")
        if order.status not in (OrderStatus.PENDING.value, OrderStatus.PENDING_DATA.value):
            raise InvalidOrderStateException(f"Cannot cancel order in status {order.status}")
        order.status = OrderStatus.CANCELLED.value
        order.status_reason = "Cancelled by user"
        db.add(order)
        await db.commit()
        await db.refresh(order)
        return OrderResponse.model_validate(order)

    async def process_session(
        self,
        db: AsyncSession,
        *,
        competition_id: uuid.UUID,
        req: ProcessSessionRequest,
    ) -> ProcessSessionResponse:
        comp = await competition_crud.get(db, competition_id)
        if comp is None:
            raise CompetitionNotFoundException(f"Competition {competition_id} not found")
        summary = await service.process_session_for_competition(
            db,
            competition=comp,
            trade_date=req.trade_date,
        )
        await db.commit()
        return ProcessSessionResponse(
            competition_id=comp.id,
            trade_date=req.trade_date,
            orders_filled=summary.orders_filled,
            orders_cancelled=summary.orders_cancelled,
            orders_expired=summary.orders_expired,
            orders_pending_data=summary.orders_pending_data,
            stops_or_targets_triggered=summary.stops_or_targets_triggered,
            splits_adjusted=summary.splits_adjusted,
            snapshots_written=summary.snapshots_written,
        )


trading_controller = TradingController()
