"""Thin FastAPI router for the agents domain (mounted at ``/api/v1/agents``)."""

from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.dependencies.auth import get_current_active_user
from app.domains.agents.controller import agent_controller
from app.domains.agents.schemas import (
    AgentEvaluateRequest,
    AgentEvaluateResponse,
    AgentNewsTestResponse,
    AgentRunDetailResponse,
    AgentRunRequest,
    AgentRunResponse,
    BlindDecisionRevealResponse,
    SealedDecisionStatusResponse,
)
from app.models.user import User
from app.schemas.common import ApiResponse, PaginatedApiResponse

router = APIRouter()

DbSessionDep = Annotated[AsyncSession, Depends(get_db)]
CurrentUserDep = Annotated[User, Depends(get_current_active_user)]


@router.get(
    "/news-test",
    response_model=ApiResponse[AgentNewsTestResponse],
    status_code=status.HTTP_200_OK,
    summary="Test the AI news search tool directly for a symbol (with raw vs filtered diagnostics)",
    tags=["agents"],
)
async def test_news_search(
    _user: CurrentUserDep,
    symbol: Annotated[str, Query(min_length=1, max_length=32)],
    company_name: Annotated[str | None, Query(max_length=120)] = None,
    max_results: Annotated[int | None, Query(ge=1, le=20)] = None,
) -> ApiResponse[AgentNewsTestResponse]:
    result = await agent_controller.test_news_search(
        symbol=symbol,
        company_name=company_name,
        max_results=max_results,
    )
    return ApiResponse.ok(result, message="News search test completed")


@router.post(
    "/evaluate",
    response_model=ApiResponse[AgentEvaluateResponse],
    status_code=status.HTTP_200_OK,
    summary="Statelessly evaluate a single symbol with Bull/Bear debate (for direct AI testing)",
    tags=["agents"],
)
async def evaluate_symbol(
    payload: AgentEvaluateRequest,
    db: DbSessionDep,
    _user: CurrentUserDep,
) -> ApiResponse[AgentEvaluateResponse]:
    result = await agent_controller.evaluate_symbol(db, payload=payload)
    return ApiResponse.ok(result, message="Agent evaluation completed")


@router.post(
    "/runs",
    response_model=ApiResponse[AgentRunDetailResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Trigger an AI scanner + LangGraph Bull/Bear debate run on a frozen snapshot",
    tags=["agents"],
)
async def trigger_agent_run(
    payload: AgentRunRequest,
    db: DbSessionDep,
    _user: CurrentUserDep,
) -> ApiResponse[AgentRunDetailResponse]:
    result = await agent_controller.trigger_run(db, payload=payload)
    return ApiResponse.ok(result, message="Agent run completed")


@router.get(
    "/runs",
    response_model=PaginatedApiResponse[AgentRunResponse],
    status_code=status.HTTP_200_OK,
    summary="List agent debate runs",
    tags=["agents"],
)
async def list_agent_runs(
    db: DbSessionDep,
    competition_id: Annotated[UUID | None, Query()] = None,
    run_status: Annotated[str | None, Query(alias="status")] = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PaginatedApiResponse[AgentRunResponse]:
    items, total = await agent_controller.list_runs(
        db,
        competition_id=competition_id,
        status=run_status,
        skip=skip,
        limit=limit,
    )
    return PaginatedApiResponse.ok(items, total=total, skip=skip, limit=limit)


@router.get(
    "/runs/{run_id}",
    response_model=ApiResponse[AgentRunDetailResponse],
    status_code=status.HTTP_200_OK,
    summary="Get agent run detail including Bull/Bear debates and LLM call logs",
    tags=["agents"],
)
async def get_agent_run(
    run_id: UUID,
    db: DbSessionDep,
) -> ApiResponse[AgentRunDetailResponse]:
    result = await agent_controller.get_run(db, run_id=run_id)
    return ApiResponse.ok(result)


@router.get(
    "/competitions/{competition_id}/sealed-status",
    response_model=ApiResponse[SealedDecisionStatusResponse],
    status_code=status.HTTP_200_OK,
    summary="Check whether the AI decision is sealed pending human submission",
    tags=["agents"],
)
async def get_sealed_status(
    competition_id: UUID,
    db: DbSessionDep,
    execution_date: Annotated[date, Query()],
) -> ApiResponse[SealedDecisionStatusResponse]:
    result = await agent_controller.get_sealed_status(
        db,
        competition_id=competition_id,
        execution_date=execution_date,
    )
    return ApiResponse.ok(result)


@router.get(
    "/competitions/{competition_id}/decisions",
    response_model=ApiResponse[BlindDecisionRevealResponse],
    status_code=status.HTTP_200_OK,
    summary="Fetch AI decision for a session respecting blind-mode sealing",
    tags=["agents"],
)
async def get_blind_decision(
    competition_id: UUID,
    db: DbSessionDep,
    execution_date: Annotated[date, Query()],
) -> ApiResponse[BlindDecisionRevealResponse]:
    result = await agent_controller.get_blind_decision(
        db,
        competition_id=competition_id,
        execution_date=execution_date,
    )
    return ApiResponse.ok(result)
