"""Business orchestration controller for the analytics domain."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.analytics.service import analytics_service

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.domains.analytics.schemas import (
        CalibrationResponse,
        CompetitionLeaderboardResponse,
        PortfolioAnalyticsResponse,
    )


class AnalyticsController:
    """Thin controller delegating analytics reads to ``AnalyticsService``."""

    async def get_portfolio_analytics(self, db: AsyncSession, portfolio_id: UUID) -> PortfolioAnalyticsResponse:
        return await analytics_service.get_portfolio_analytics(db, portfolio_id)

    async def get_competition_leaderboard(
        self,
        db: AsyncSession,
        competition_id: UUID,
    ) -> CompetitionLeaderboardResponse:
        return await analytics_service.get_competition_leaderboard(db, competition_id)

    async def get_ai_calibration(self, db: AsyncSession, competition_id: UUID) -> CalibrationResponse:
        return await analytics_service.get_ai_calibration(db, competition_id)


analytics_controller = AnalyticsController()
