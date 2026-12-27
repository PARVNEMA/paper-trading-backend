"""Thin FastAPI router for frozen point-in-time snapshots (mounted under ``/api/v1/snapshots``)."""

from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.dependencies.auth import get_current_active_user
from app.domains.analysis.controller import analysis_controller
from app.domains.analysis.schemas import (
    SnapshotCreateRequest,
    SnapshotDetailResponse,
    SnapshotNewsItemResponse,
    SnapshotResponse,
)
from app.models.user import User
from app.schemas.common import ApiResponse, PaginatedApiResponse

router = APIRouter()

DbSessionDep = Annotated[AsyncSession, Depends(get_db)]
ActiveUserDep = Annotated[User, Depends(get_current_active_user)]


@router.post(
    "",
    response_model=ApiResponse[SnapshotDetailResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Freeze a point-in-time snapshot of candles, indicators, and news IDs",
)
async def create_snapshot(
    payload: SnapshotCreateRequest,
    db: DbSessionDep,
    _current_user: ActiveUserDep,
) -> ApiResponse[SnapshotDetailResponse]:
    """Create (or return existing) immutable SHA-256 hashed snapshot."""
    data = await analysis_controller.create_snapshot(db, payload=payload)
    return ApiResponse.ok(data, message="Snapshot frozen")


@router.get(
    "",
    response_model=PaginatedApiResponse[SnapshotResponse],
    status_code=status.HTTP_200_OK,
    summary="List frozen snapshots",
)
async def list_snapshots(
    db: DbSessionDep,
    competition_id: UUID | None = None,
    trade_date: date | None = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedApiResponse[SnapshotResponse]:
    """List frozen snapshots with optional competition and trade-date filters."""
    items, total = await analysis_controller.list_snapshots(
        db,
        competition_id=competition_id,
        trade_date=trade_date,
        skip=skip,
        limit=limit,
    )
    return PaginatedApiResponse.ok(items, total=total, skip=skip, limit=limit)


@router.get(
    "/{snapshot_id}",
    response_model=ApiResponse[SnapshotDetailResponse],
    status_code=status.HTTP_200_OK,
    summary="Get a frozen snapshot with asset states and pinned news IDs",
)
async def get_snapshot(snapshot_id: UUID, db: DbSessionDep) -> ApiResponse[SnapshotDetailResponse]:
    """Return the exact immutable snapshot shared by Human and AI."""
    data = await analysis_controller.get_snapshot(db, snapshot_id=snapshot_id)
    return ApiResponse.ok(data)


@router.get(
    "/{snapshot_id}/news",
    response_model=PaginatedApiResponse[SnapshotNewsItemResponse],
    status_code=status.HTTP_200_OK,
    summary="List pinned news articles inside a frozen snapshot",
)
async def list_snapshot_news(
    snapshot_id: UUID,
    db: DbSessionDep,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> PaginatedApiResponse[SnapshotNewsItemResponse]:
    """List immutable news items attached to ``snapshot_id``."""
    items, total = await analysis_controller.list_snapshot_news(
        db,
        snapshot_id=snapshot_id,
        skip=skip,
        limit=limit,
    )
    return PaginatedApiResponse.ok(items, total=total, skip=skip, limit=limit)
