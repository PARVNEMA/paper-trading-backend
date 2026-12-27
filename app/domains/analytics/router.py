"""Thin FastAPI router for analytics & scheduler status (mounted at ``/api/v1/analytics``)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.domains.analytics.controller import analytics_controller
from app.domains.analytics.schemas import (
    CalibrationResponse,
    CompetitionLeaderboardResponse,
    PortfolioAnalyticsResponse,
    SchedulerStatusResponse,
)
from app.schemas.common import ApiResponse

router = APIRouter()

DbSessionDep = Annotated[AsyncSession, Depends(get_db)]


@router.get(
    "/portfolios/{portfolio_id}",
    response_model=ApiResponse[PortfolioAnalyticsResponse],
    status_code=status.HTTP_200_OK,
    summary="Get risk-adjusted analytics, trade stats, and equity curve for a portfolio",
    tags=["analytics"],
)
async def get_portfolio_analytics(
    portfolio_id: UUID,
    db: DbSessionDep,
) -> ApiResponse[PortfolioAnalyticsResponse]:
    result = await analytics_controller.get_portfolio_analytics(db, portfolio_id)
    return ApiResponse.ok(result)


@router.get(
    "/competitions/{competition_id}/leaderboard",
    response_model=ApiResponse[CompetitionLeaderboardResponse],
    status_code=status.HTTP_200_OK,
    summary="Get side-by-side Human vs AI vs NIFTY 50 leaderboard with alpha",
    tags=["analytics"],
)
async def get_competition_leaderboard(
    competition_id: UUID,
    db: DbSessionDep,
) -> ApiResponse[CompetitionLeaderboardResponse]:
    result = await analytics_controller.get_competition_leaderboard(db, competition_id)
    return ApiResponse.ok(result)


@router.get(
    "/competitions/{competition_id}/calibration",
    response_model=ApiResponse[CalibrationResponse],
    status_code=status.HTTP_200_OK,
    summary="Get AI confidence calibration buckets and Brier score",
    tags=["analytics"],
)
async def get_ai_calibration(
    competition_id: UUID,
    db: DbSessionDep,
) -> ApiResponse[CalibrationResponse]:
    result = await analytics_controller.get_ai_calibration(db, competition_id)
    return ApiResponse.ok(result)


@router.get(
    "/scheduler/status",
    response_model=ApiResponse[SchedulerStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Get IST APScheduler status and configured job schedule",
    tags=["analytics"],
)
async def get_scheduler_status() -> ApiResponse[SchedulerStatusResponse]:
    return ApiResponse.ok(analytics_controller.get_scheduler_status())
