"""Thin FastAPI router for competitions."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.dependencies.auth import get_current_active_user
from app.domains.competitions.controller import competition_controller
from app.domains.competitions.models import CompetitionMode, CompetitionStatus
from app.domains.competitions.schemas import (
    CompetitionCreate,
    CompetitionResponse,
    CompetitionUpdate,
)
from app.models.user import User
from app.schemas.common import ApiResponse, PaginatedApiResponse

router = APIRouter()

DbSessionDep = Annotated[AsyncSession, Depends(get_db)]
ActiveUserDep = Annotated[User, Depends(get_current_active_user)]


@router.post(
    "",
    response_model=ApiResponse[CompetitionResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Create a new live or replay competition",
)
async def create_competition(
    payload: CompetitionCreate,
    db: DbSessionDep,
    _current_user: ActiveUserDep,
) -> ApiResponse[CompetitionResponse]:
    """Create an isolated paper-trading competition container."""
    data = await competition_controller.create_competition(db, payload=payload)
    return ApiResponse.ok(data, message="Competition created")


@router.get(
    "",
    response_model=PaginatedApiResponse[CompetitionResponse],
    status_code=status.HTTP_200_OK,
    summary="List competitions",
)
async def list_competitions(
    db: DbSessionDep,
    mode: CompetitionMode | None = None,
    status_filter: Annotated[CompetitionStatus | None, Query(alias="status")] = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedApiResponse[CompetitionResponse]:
    """List competitions with optional mode/status filters."""
    items, total = await competition_controller.list_competitions(
        db,
        mode=mode,
        status=status_filter,
        skip=skip,
        limit=limit,
    )
    return PaginatedApiResponse.ok(items, total=total, skip=skip, limit=limit)


@router.get(
    "/{competition_id}",
    response_model=ApiResponse[CompetitionResponse],
    status_code=status.HTTP_200_OK,
    summary="Get a competition by ID",
)
async def get_competition(
    competition_id: UUID,
    db: DbSessionDep,
) -> ApiResponse[CompetitionResponse]:
    """Return a single competition."""
    data = await competition_controller.get_competition(db, competition_id=competition_id)
    return ApiResponse.ok(data)


@router.patch(
    "/{competition_id}",
    response_model=ApiResponse[CompetitionResponse],
    status_code=status.HTTP_200_OK,
    summary="Update a competition",
)
async def update_competition(
    competition_id: UUID,
    payload: CompetitionUpdate,
    db: DbSessionDep,
    _current_user: ActiveUserDep,
) -> ApiResponse[CompetitionResponse]:
    """Update mutable metadata/config on a competition."""
    data = await competition_controller.update_competition(
        db,
        competition_id=competition_id,
        payload=payload,
    )
    return ApiResponse.ok(data, message="Competition updated")
