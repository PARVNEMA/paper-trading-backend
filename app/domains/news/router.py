"""Thin FastAPI router for news ingestion and point-in-time queries."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.dependencies.auth import get_current_active_user
from app.domains.news.controller import news_controller
from app.domains.news.schemas import NewsItemResponse, NewsSyncRequest, NewsSyncResponse
from app.models.user import User
from app.schemas.common import ApiResponse, PaginatedApiResponse

router = APIRouter()

DbSessionDep = Annotated[AsyncSession, Depends(get_db)]
ActiveUserDep = Annotated[User, Depends(get_current_active_user)]


@router.post(
    "/sync",
    response_model=ApiResponse[NewsSyncResponse],
    status_code=status.HTTP_200_OK,
    summary="Fetch, sanitize, deduplicate, and link free RSS news feeds",
)
async def sync_news(
    payload: NewsSyncRequest,
    db: DbSessionDep,
    _current_user: ActiveUserDep,
) -> ApiResponse[NewsSyncResponse]:
    """Ingest RSS news feeds into PostgreSQL with URL/fuzzy dedup and entity linking."""
    data = await news_controller.sync_news(db, payload=payload)
    return ApiResponse.ok(data, message="News feeds synced")


@router.get(
    "",
    response_model=PaginatedApiResponse[NewsItemResponse],
    status_code=status.HTTP_200_OK,
    summary="List news articles with optional symbol and point-in-time cutoff",
)
async def list_news(
    db: DbSessionDep,
    symbol: str | None = None,
    cutoff_utc: datetime | None = None,
    lookback_hours: Annotated[int | None, Query(ge=1, le=720)] = None,
    include_duplicates: bool = False,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedApiResponse[NewsItemResponse]:
    """List ingested news items obeying ``published_at <= cutoff_utc`` and ``fetched_at <= cutoff_utc``."""
    items, total = await news_controller.list_news(
        db,
        symbol=symbol,
        cutoff_utc=cutoff_utc,
        lookback_hours=lookback_hours,
        include_duplicates=include_duplicates,
        skip=skip,
        limit=limit,
    )
    return PaginatedApiResponse.ok(items, total=total, skip=skip, limit=limit)


@router.get(
    "/{news_id}",
    response_model=ApiResponse[NewsItemResponse],
    status_code=status.HTTP_200_OK,
    summary="Get a single news article with linked stock symbols",
)
async def get_news_item(news_id: UUID, db: DbSessionDep) -> ApiResponse[NewsItemResponse]:
    """Fetch one news article by ID."""
    data = await news_controller.get_news_item(db, news_id=news_id)
    return ApiResponse.ok(data)
