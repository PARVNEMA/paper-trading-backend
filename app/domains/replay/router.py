"""Thin FastAPI router for the replay domain (mounted under ``/api/v1/replay``)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.dependencies.auth import get_current_active_user
from app.domains.replay.controller import replay_controller
from app.domains.replay.schemas import ReplayRunRequest, ReplayRunResponse
from app.models.user import User
from app.schemas.common import ApiResponse

router = APIRouter()

DbSessionDep = Annotated[AsyncSession, Depends(get_db)]
CurrentUserDep = Annotated[User, Depends(get_current_active_user)]


@router.post(
    "/run",
    response_model=ApiResponse[ReplayRunResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Run a deterministic historical replay into an isolated REPLAY competition",
)
async def run_replay(
    req: ReplayRunRequest,
    db: DbSessionDep,
    _user: CurrentUserDep,
) -> ApiResponse[ReplayRunResponse]:
    data = await replay_controller.run_replay(db, req=req)
    return ApiResponse.ok(data, message="Replay completed")
