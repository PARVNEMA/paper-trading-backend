"""Async SQLAlchemy read queries for analytics and calibration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import select

from app.domains.trading.models import Portfolio, PortfolioOwnerType, PortfolioSnapshot, Trade, TradingDecision

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


class CRUDAnalytics:
    """Read-only repository aggregating snapshots, trades, and decisions."""

    async def get_portfolio(self, db: AsyncSession, portfolio_id: UUID) -> Portfolio | None:
        return await db.get(Portfolio, portfolio_id)

    async def list_competition_portfolios(self, db: AsyncSession, competition_id: UUID) -> list[Portfolio]:
        stmt = select(Portfolio).where(Portfolio.competition_id == competition_id).order_by(Portfolio.owner_type.asc())
        return list((await db.execute(stmt)).scalars().all())

    async def get_portfolio_snapshots(self, db: AsyncSession, portfolio_id: UUID) -> list[PortfolioSnapshot]:
        stmt = (
            select(PortfolioSnapshot)
            .where(PortfolioSnapshot.portfolio_id == portfolio_id)
            .order_by(PortfolioSnapshot.snapshot_date.asc())
        )
        return list((await db.execute(stmt)).scalars().all())

    async def get_portfolio_trades(self, db: AsyncSession, portfolio_id: UUID) -> list[Trade]:
        stmt = (
            select(Trade)
            .where(Trade.portfolio_id == portfolio_id)
            .order_by(Trade.exit_date.asc(), Trade.created_at.asc())
        )
        return list((await db.execute(stmt)).scalars().all())

    async def get_ai_decisions_for_calibration(
        self,
        db: AsyncSession,
        competition_id: UUID,
    ) -> list[TradingDecision]:
        stmt = (
            select(TradingDecision)
            .where(
                TradingDecision.competition_id == competition_id,
                TradingDecision.owner_type == PortfolioOwnerType.AI.value,
                TradingDecision.confidence.is_not(None),
                TradingDecision.symbol.is_not(None),
            )
            .order_by(TradingDecision.execution_date.asc())
        )
        return list((await db.execute(stmt)).scalars().all())


analytics_crud = CRUDAnalytics()
