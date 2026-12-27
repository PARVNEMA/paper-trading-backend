"""Async SQLAlchemy 2.0 repositories for the trading domain.

All mutating methods use ``flush()`` so ``controller.py`` (or ``ReplayRunner``)
owns the single atomic ``commit()`` boundary.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from app.domains.trading.models import (
    Order,
    OrderFill,
    OrderStatus,
    Portfolio,
    PortfolioCashLedger,
    PortfolioSnapshot,
    Position,
    PositionStatus,
    RiskCheck,
    Trade,
    TradingDecision,
)

if TYPE_CHECKING:
    import uuid
    from datetime import date

    from sqlalchemy.ext.asyncio import AsyncSession


class CRUDPortfolio:
    """Repository for portfolios and append-only cash ledger entries."""

    async def get(self, db: AsyncSession, portfolio_id: uuid.UUID) -> Portfolio | None:
        return await db.get(Portfolio, portfolio_id)

    async def get_for_update(self, db: AsyncSession, portfolio_id: uuid.UUID) -> Portfolio | None:
        """Fetch portfolio with ``SELECT ... FOR UPDATE`` (safe no-op on SQLite)."""
        stmt = select(Portfolio).where(Portfolio.id == portfolio_id).with_for_update()
        return (await db.execute(stmt)).scalars().first()

    async def get_by_competition_and_owner(
        self,
        db: AsyncSession,
        *,
        competition_id: uuid.UUID,
        owner_type: str,
    ) -> Portfolio | None:
        stmt = select(Portfolio).where(
            Portfolio.competition_id == competition_id,
            Portfolio.owner_type == owner_type,
        )
        return (await db.execute(stmt)).scalars().first()

    async def list_by_competition(
        self,
        db: AsyncSession,
        *,
        competition_id: uuid.UUID,
    ) -> list[Portfolio]:
        stmt = select(Portfolio).where(Portfolio.competition_id == competition_id).order_by(Portfolio.owner_type.asc())
        return list((await db.execute(stmt)).scalars().all())

    async def create(
        self,
        db: AsyncSession,
        *,
        competition_id: uuid.UUID,
        owner_type: str,
        name: str,
        starting_capital: Decimal,
        is_risk_exempt: bool = False,
    ) -> Portfolio:
        portfolio = Portfolio(
            competition_id=competition_id,
            owner_type=owner_type,
            name=name,
            starting_capital=starting_capital,
            current_cash=Decimal("0.00"),
            is_risk_exempt=is_risk_exempt,
        )
        db.add(portfolio)
        await db.flush()
        return portfolio

    async def append_ledger_entry(
        self,
        db: AsyncSession,
        *,
        portfolio: Portfolio,
        entry_type: str,
        amount: Decimal,
        entry_date: date,
        reference_type: str | None = None,
        reference_id: str | None = None,
        description: str | None = None,
    ) -> PortfolioCashLedger:
        """Append an immutable cash ledger entry and update cached balance atomically."""
        new_balance = (portfolio.current_cash + amount).quantize(Decimal("0.01"))
        entry = PortfolioCashLedger(
            portfolio_id=portfolio.id,
            entry_type=entry_type,
            amount=amount.quantize(Decimal("0.01")),
            balance_after=new_balance,
            entry_date=entry_date,
            reference_type=reference_type,
            reference_id=reference_id,
            description=description,
        )
        portfolio.current_cash = new_balance
        db.add(entry)
        db.add(portfolio)
        await db.flush()
        return entry

    async def get_ledger_sum(self, db: AsyncSession, portfolio_id: uuid.UUID) -> Decimal:
        stmt = select(func.coalesce(func.sum(PortfolioCashLedger.amount), Decimal("0.00"))).where(
            PortfolioCashLedger.portfolio_id == portfolio_id
        )
        result = (await db.execute(stmt)).scalar_one()
        return Decimal(str(result)).quantize(Decimal("0.01"))

    async def list_ledger(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[PortfolioCashLedger], int]:
        stmt = (
            select(PortfolioCashLedger)
            .where(PortfolioCashLedger.portfolio_id == portfolio_id)
            .order_by(PortfolioCashLedger.created_at.asc(), PortfolioCashLedger.id.asc())
            .offset(skip)
            .limit(limit)
        )
        count_stmt = (
            select(func.count())
            .select_from(PortfolioCashLedger)
            .where(PortfolioCashLedger.portfolio_id == portfolio_id)
        )
        items = list((await db.execute(stmt)).scalars().all())
        total = (await db.execute(count_stmt)).scalar_one()
        return items, total


class CRUDTradingRecords:
    """Repository for decisions, orders, fills, positions, trades, risk checks, and snapshots."""

    async def create_decision(self, db: AsyncSession, decision: TradingDecision) -> TradingDecision:
        db.add(decision)
        await db.flush()
        return decision

    async def list_decisions(
        self,
        db: AsyncSession,
        *,
        competition_id: uuid.UUID,
        portfolio_id: uuid.UUID | None = None,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[TradingDecision], int]:
        stmt = select(TradingDecision).where(TradingDecision.competition_id == competition_id)
        count_stmt = (
            select(func.count()).select_from(TradingDecision).where(TradingDecision.competition_id == competition_id)
        )
        if portfolio_id is not None:
            stmt = stmt.where(TradingDecision.portfolio_id == portfolio_id)
            count_stmt = count_stmt.where(TradingDecision.portfolio_id == portfolio_id)
        stmt = stmt.order_by(TradingDecision.created_at.desc()).offset(skip).limit(limit)
        items = list((await db.execute(stmt)).scalars().all())
        total = (await db.execute(count_stmt)).scalar_one()
        return items, total

    async def create_order(self, db: AsyncSession, order: Order) -> Order:
        db.add(order)
        await db.flush()
        return order

    async def get_order(self, db: AsyncSession, order_id: uuid.UUID) -> Order | None:
        return await db.get(Order, order_id)

    async def list_orders(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID | None = None,
        competition_id: uuid.UUID | None = None,
        status: OrderStatus | None = None,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[Order], int]:
        stmt = select(Order)
        count_stmt = select(func.count()).select_from(Order)
        if portfolio_id is not None:
            stmt = stmt.where(Order.portfolio_id == portfolio_id)
            count_stmt = count_stmt.where(Order.portfolio_id == portfolio_id)
        if competition_id is not None:
            stmt = stmt.where(Order.competition_id == competition_id)
            count_stmt = count_stmt.where(Order.competition_id == competition_id)
        if status is not None:
            stmt = stmt.where(Order.status == status.value)
            count_stmt = count_stmt.where(Order.status == status.value)
        stmt = stmt.order_by(Order.created_at.desc()).offset(skip).limit(limit)
        items = list((await db.execute(stmt)).scalars().all())
        total = (await db.execute(count_stmt)).scalar_one()
        return items, total

    async def get_executable_orders(
        self,
        db: AsyncSession,
        *,
        competition_id: uuid.UUID,
        trade_date: date,
    ) -> list[Order]:
        stmt = (
            select(Order)
            .where(
                Order.competition_id == competition_id,
                Order.execution_date <= trade_date,
                Order.status.in_([OrderStatus.PENDING.value, OrderStatus.PENDING_DATA.value]),
            )
            .order_by(Order.execution_date.asc(), Order.created_at.asc())
        )
        return list((await db.execute(stmt)).scalars().all())

    async def count_orders_for_day(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
        decision_date: date,
    ) -> int:
        stmt = (
            select(func.count())
            .select_from(Order)
            .where(
                Order.portfolio_id == portfolio_id,
                Order.decision_date == decision_date,
                Order.status.notin_([OrderStatus.REJECTED.value, OrderStatus.CANCELLED.value]),
            )
        )
        return (await db.execute(stmt)).scalar_one()

    async def create_fill(self, db: AsyncSession, fill: OrderFill) -> OrderFill:
        db.add(fill)
        await db.flush()
        return fill

    async def create_risk_check(self, db: AsyncSession, check: RiskCheck) -> RiskCheck:
        db.add(check)
        await db.flush()
        return check

    async def get_open_position(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
        symbol: str,
    ) -> Position | None:
        stmt = select(Position).where(
            Position.portfolio_id == portfolio_id,
            Position.symbol == symbol.upper(),
            Position.status == PositionStatus.OPEN.value,
        )
        return (await db.execute(stmt)).scalars().first()

    async def list_positions(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
        status: PositionStatus | None = None,
    ) -> list[Position]:
        stmt = select(Position).where(Position.portfolio_id == portfolio_id)
        if status is not None:
            stmt = stmt.where(Position.status == status.value)
        stmt = stmt.order_by(Position.entry_date.desc(), Position.symbol.asc())
        return list((await db.execute(stmt)).scalars().all())

    async def create_position(self, db: AsyncSession, position: Position) -> Position:
        db.add(position)
        await db.flush()
        return position

    async def create_trade(self, db: AsyncSession, trade: Trade) -> Trade:
        db.add(trade)
        await db.flush()
        return trade

    async def list_trades(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[Trade], int]:
        stmt = (
            select(Trade)
            .where(Trade.portfolio_id == portfolio_id)
            .order_by(Trade.exit_date.desc(), Trade.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
        count_stmt = select(func.count()).select_from(Trade).where(Trade.portfolio_id == portfolio_id)
        items = list((await db.execute(stmt)).scalars().all())
        total = (await db.execute(count_stmt)).scalar_one()
        return items, total

    async def get_realized_pnl_sum(self, db: AsyncSession, portfolio_id: uuid.UUID) -> Decimal:
        stmt = select(func.coalesce(func.sum(Trade.net_pnl), Decimal("0.00"))).where(Trade.portfolio_id == portfolio_id)
        return Decimal(str((await db.execute(stmt)).scalar_one())).quantize(Decimal("0.01"))

    async def get_latest_snapshot(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
        before_date: date | None = None,
    ) -> PortfolioSnapshot | None:
        stmt = select(PortfolioSnapshot).where(PortfolioSnapshot.portfolio_id == portfolio_id)
        if before_date is not None:
            stmt = stmt.where(PortfolioSnapshot.snapshot_date < before_date)
        stmt = stmt.order_by(PortfolioSnapshot.snapshot_date.desc()).limit(1)
        return (await db.execute(stmt)).scalars().first()

    async def get_peak_equity(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
    ) -> Decimal:
        stmt = select(func.max(PortfolioSnapshot.total_equity)).where(PortfolioSnapshot.portfolio_id == portfolio_id)
        val = (await db.execute(stmt)).scalar_one_or_none()
        return Decimal(str(val)).quantize(Decimal("0.01")) if val is not None else Decimal("0.00")

    async def get_snapshot_by_date(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
        snapshot_date: date,
    ) -> PortfolioSnapshot | None:
        stmt = select(PortfolioSnapshot).where(
            PortfolioSnapshot.portfolio_id == portfolio_id,
            PortfolioSnapshot.snapshot_date == snapshot_date,
        )
        return (await db.execute(stmt)).scalars().first()

    async def list_snapshots(
        self,
        db: AsyncSession,
        *,
        portfolio_id: uuid.UUID,
    ) -> list[PortfolioSnapshot]:
        stmt = (
            select(PortfolioSnapshot)
            .where(PortfolioSnapshot.portfolio_id == portfolio_id)
            .order_by(PortfolioSnapshot.snapshot_date.asc())
        )
        return list((await db.execute(stmt)).scalars().all())


portfolio_crud = CRUDPortfolio()
trading_crud = CRUDTradingRecords()
