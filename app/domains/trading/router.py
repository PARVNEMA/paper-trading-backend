"""Thin FastAPI router for the trading domain (mounted under ``/api/v1/trading``)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.dependencies.auth import get_current_active_user
from app.domains.trading.controller import trading_controller
from app.domains.trading.models import OrderStatus, PositionStatus
from app.domains.trading.schemas import (
    DecisionResponse,
    DecisionSubmitRequest,
    DecisionSubmitResponse,
    LedgerListResponse,
    OrderCreateRequest,
    OrderResponse,
    PortfolioInitResponse,
    PortfolioResponse,
    PortfolioSnapshotResponse,
    PortfolioSummaryResponse,
    PositionResponse,
    ProcessSessionRequest,
    ProcessSessionResponse,
    TradeResponse,
)
from app.models.user import User
from app.schemas.common import ApiResponse, PaginatedApiResponse

router = APIRouter()

DbSessionDep = Annotated[AsyncSession, Depends(get_db)]
CurrentUserDep = Annotated[User, Depends(get_current_active_user)]


@router.post(
    "/competitions/{competition_id}/init-portfolios",
    response_model=ApiResponse[PortfolioInitResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Initialize HUMAN, AI, and BENCHMARK portfolios for a competition",
)
async def init_portfolios(
    competition_id: uuid.UUID,
    db: DbSessionDep,
    _user: CurrentUserDep,
) -> ApiResponse[PortfolioInitResponse]:
    data = await trading_controller.init_portfolios(db, competition_id=competition_id)
    return ApiResponse.ok(data, message="Portfolios initialized")


@router.get(
    "/competitions/{competition_id}/portfolios",
    response_model=PaginatedApiResponse[PortfolioResponse],
    summary="List portfolios for a competition",
)
async def list_portfolios(
    competition_id: uuid.UUID,
    db: DbSessionDep,
) -> PaginatedApiResponse[PortfolioResponse]:
    items, total = await trading_controller.list_portfolios(db, competition_id=competition_id)
    return PaginatedApiResponse.ok(items, total=total)


@router.get(
    "/portfolios/{portfolio_id}/summary",
    response_model=ApiResponse[PortfolioSummaryResponse],
    summary="Get portfolio equity, P&L, and ledger reconciliation summary",
)
async def get_portfolio_summary(
    portfolio_id: uuid.UUID,
    db: DbSessionDep,
) -> ApiResponse[PortfolioSummaryResponse]:
    data = await trading_controller.get_portfolio_summary(db, portfolio_id=portfolio_id)
    return ApiResponse.ok(data)


@router.get(
    "/portfolios/{portfolio_id}/ledger",
    response_model=ApiResponse[LedgerListResponse],
    summary="Get immutable cash ledger entries for a portfolio",
)
async def list_ledger(
    portfolio_id: uuid.UUID,
    db: DbSessionDep,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ApiResponse[LedgerListResponse]:
    data = await trading_controller.list_ledger(db, portfolio_id=portfolio_id, skip=skip, limit=limit)
    return ApiResponse.ok(data)


@router.get(
    "/portfolios/{portfolio_id}/positions",
    response_model=PaginatedApiResponse[PositionResponse],
    summary="List open or closed positions for a portfolio",
)
async def list_positions(
    portfolio_id: uuid.UUID,
    db: DbSessionDep,
    position_status: Annotated[PositionStatus | None, Query(alias="status")] = None,
) -> PaginatedApiResponse[PositionResponse]:
    items, total = await trading_controller.list_positions(db, portfolio_id=portfolio_id, status=position_status)
    return PaginatedApiResponse.ok(items, total=total)


@router.get(
    "/portfolios/{portfolio_id}/trades",
    response_model=PaginatedApiResponse[TradeResponse],
    summary="List closed round-trip trades for a portfolio",
)
async def list_trades(
    portfolio_id: uuid.UUID,
    db: DbSessionDep,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> PaginatedApiResponse[TradeResponse]:
    items, total = await trading_controller.list_trades(db, portfolio_id=portfolio_id, skip=skip, limit=limit)
    return PaginatedApiResponse.ok(items, total=total, skip=skip, limit=limit)


@router.get(
    "/portfolios/{portfolio_id}/snapshots",
    response_model=PaginatedApiResponse[PortfolioSnapshotResponse],
    summary="Get daily equity curve snapshots for a portfolio",
)
async def list_snapshots(
    portfolio_id: uuid.UUID,
    db: DbSessionDep,
) -> PaginatedApiResponse[PortfolioSnapshotResponse]:
    items, total = await trading_controller.list_snapshots(db, portfolio_id=portfolio_id)
    return PaginatedApiResponse.ok(items, total=total)


@router.post(
    "/decisions",
    response_model=ApiResponse[DecisionSubmitResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Submit a human trading decision (enforces 09:00 IST deadline)",
)
async def submit_human_decision(
    req: DecisionSubmitRequest,
    db: DbSessionDep,
    _user: CurrentUserDep,
) -> ApiResponse[DecisionSubmitResponse]:
    data = await trading_controller.submit_human_decision(db, req=req)
    return ApiResponse.ok(data, message=data.message)


@router.get(
    "/decisions",
    response_model=PaginatedApiResponse[DecisionResponse],
    summary="List trading decisions for a competition",
)
async def list_decisions(
    competition_id: uuid.UUID,
    db: DbSessionDep,
    portfolio_id: uuid.UUID | None = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> PaginatedApiResponse[DecisionResponse]:
    items, total = await trading_controller.list_decisions(
        db,
        competition_id=competition_id,
        portfolio_id=portfolio_id,
        skip=skip,
        limit=limit,
    )
    return PaginatedApiResponse.ok(items, total=total, skip=skip, limit=limit)


@router.post(
    "/orders",
    response_model=ApiResponse[OrderResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Queue a validated paper order",
)
async def create_order(
    req: OrderCreateRequest,
    db: DbSessionDep,
    _user: CurrentUserDep,
) -> ApiResponse[OrderResponse]:
    data = await trading_controller.create_order(db, req=req)
    return ApiResponse.ok(data, message="Order queued")


@router.get(
    "/orders",
    response_model=PaginatedApiResponse[OrderResponse],
    summary="List paper orders",
)
async def list_orders(
    db: DbSessionDep,
    portfolio_id: uuid.UUID | None = None,
    competition_id: uuid.UUID | None = None,
    order_status: Annotated[OrderStatus | None, Query(alias="status")] = None,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> PaginatedApiResponse[OrderResponse]:
    items, total = await trading_controller.list_orders(
        db,
        portfolio_id=portfolio_id,
        competition_id=competition_id,
        status=order_status,
        skip=skip,
        limit=limit,
    )
    return PaginatedApiResponse.ok(items, total=total, skip=skip, limit=limit)


@router.post(
    "/orders/{order_id}/cancel",
    response_model=ApiResponse[OrderResponse],
    summary="Cancel a pending paper order",
)
async def cancel_order(
    order_id: uuid.UUID,
    db: DbSessionDep,
    _user: CurrentUserDep,
) -> ApiResponse[OrderResponse]:
    data = await trading_controller.cancel_order(db, order_id=order_id)
    return ApiResponse.ok(data, message="Order cancelled")


@router.post(
    "/competitions/{competition_id}/process-session",
    response_model=ApiResponse[ProcessSessionResponse],
    summary="Process pending orders, SL/target exits, and mark-to-market for a trade date",
)
async def process_session(
    competition_id: uuid.UUID,
    req: ProcessSessionRequest,
    db: DbSessionDep,
    _user: CurrentUserDep,
) -> ApiResponse[ProcessSessionResponse]:
    data = await trading_controller.process_session(db, competition_id=competition_id, req=req)
    return ApiResponse.ok(data, message="Session processed")
