"""Business orchestration controller for the analytics domain."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.config import get_settings
from app.core.scheduler import is_scheduler_running
from app.domains.analytics.schemas import SchedulerStatusResponse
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

    def get_scheduler_status(self) -> SchedulerStatusResponse:
        settings = get_settings()
        return SchedulerStatusResponse(
            enabled=settings.SCHEDULER_ENABLED,
            running=is_scheduler_running(),
            timezone=settings.MARKET_TIMEZONE,
            morning_time_ist=f"{settings.SCHEDULER_MORNING_HOUR_IST:02d}:{settings.SCHEDULER_MORNING_MINUTE_IST:02d}",
            evening_time_ist=f"{settings.SCHEDULER_EVENING_HOUR_IST:02d}:{settings.SCHEDULER_EVENING_MINUTE_IST:02d}",
        )


analytics_controller = AnalyticsController()
