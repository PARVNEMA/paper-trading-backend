"""Pydantic v2 schemas for the trading domain."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domains.trading.models import (
    DecisionAction,
    DecisionStatus,
    LedgerEntryType,
    OrderSide,
    OrderStatus,
    OrderType,
    PortfolioOwnerType,
    PositionStatus,
)


class PortfolioCreate(BaseModel):
    """Schema to initialize a portfolio (internal/service use)."""

    competition_id: uuid.UUID
    owner_type: PortfolioOwnerType
    name: str = Field(min_length=1, max_length=120)
    starting_capital: Decimal = Field(gt=Decimal("0"))
    is_risk_exempt: bool = False


class PortfolioResponse(BaseModel):
    """Public portfolio representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    competition_id: uuid.UUID
    owner_type: str
    name: str
    starting_capital: Decimal
    current_cash: Decimal
    is_risk_exempt: bool
    currency: str
    created_at: datetime
    updated_at: datetime


class PortfolioSummaryResponse(BaseModel):
    """Portfolio summary with live equity, positions, and ledger check."""

    portfolio: PortfolioResponse
    positions_value: Decimal
    total_equity: Decimal
    unrealized_pnl: Decimal
    realized_pnl: Decimal
    ledger_sum: Decimal
    ledger_reconciled: bool
    open_positions_count: int


class LedgerEntryResponse(BaseModel):
    """Immutable cash ledger row."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    portfolio_id: uuid.UUID
    entry_type: LedgerEntryType
    amount: Decimal
    balance_after: Decimal
    entry_date: date
    reference_type: str | None = None
    reference_id: str | None = None
    description: str | None = None
    created_at: datetime


class LedgerListResponse(BaseModel):
    """Paginated cash ledger response."""

    items: list[LedgerEntryResponse]
    total: int
    ledger_sum: Decimal
    reconciled: bool


class DecisionSubmitRequest(BaseModel):
    """Request payload for submitting a Human (or benchmark) trading decision."""

    competition_id: uuid.UUID
    symbol: str | None = Field(default=None, max_length=32)
    action: DecisionAction
    decision_date: date | None = None
    execution_date: date | None = None
    order_type: OrderType = OrderType.MARKET_NEXT_OPEN
    limit_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    stop_loss: Decimal | None = Field(default=None, gt=Decimal("0"))
    target_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    reference_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    quantity: int | None = Field(default=None, ge=1)
    thesis: str | None = Field(default=None, max_length=2000)
    confidence: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))

    @model_validator(mode="after")
    def validate_action_fields(self) -> DecisionSubmitRequest:
        if self.action in (DecisionAction.BUY, DecisionAction.SELL) and not self.symbol:
            raise ValueError("symbol is required for BUY and SELL decisions")
        if self.order_type == OrderType.LIMIT and self.limit_price is None:
            raise ValueError("limit_price is required for LIMIT orders")
        if self.action == DecisionAction.BUY:
            if self.stop_loss is None:
                raise ValueError("stop_loss is required for BUY decisions")
            ref = self.limit_price or self.reference_price
            if ref is not None and self.stop_loss >= ref:
                raise ValueError("stop_loss must be strictly below entry/reference price for BUY")
            if ref is not None and self.target_price is not None and self.target_price <= ref:
                raise ValueError("target_price must be strictly above entry/reference price for BUY")
        return self


class DecisionResponse(BaseModel):
    """Decision record returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    competition_id: uuid.UUID
    portfolio_id: uuid.UUID
    owner_type: str
    symbol: str | None = None
    action: str
    decision_date: date
    execution_date: date
    submitted_at_utc: datetime
    deadline_utc: datetime
    status: DecisionStatus
    order_type: str
    limit_price: Decimal | None = None
    stop_loss: Decimal | None = None
    target_price: Decimal | None = None
    thesis: str | None = None
    confidence: Decimal | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class DecisionSubmitResponse(BaseModel):
    """Result of submitting a decision (including optional queued order)."""

    decision: DecisionResponse
    order: OrderResponse | None = None
    risk_check: RiskCheckResponse | None = None
    late_submission: bool = False
    message: str


class OrderCreateRequest(BaseModel):
    """Request payload to queue a paper order directly."""

    portfolio_id: uuid.UUID
    symbol: str = Field(min_length=1, max_length=32)
    side: OrderSide
    order_type: OrderType = OrderType.MARKET_NEXT_OPEN
    quantity: int | None = Field(default=None, ge=1)
    reference_price: Decimal = Field(gt=Decimal("0"))
    limit_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    stop_loss: Decimal | None = Field(default=None, gt=Decimal("0"))
    target_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    decision_date: date | None = None
    execution_date: date | None = None

    @model_validator(mode="after")
    def validate_order(self) -> OrderCreateRequest:
        if self.order_type == OrderType.LIMIT and self.limit_price is None:
            raise ValueError("limit_price is required for LIMIT orders")
        if self.side == OrderSide.BUY:
            if self.stop_loss is None:
                raise ValueError("stop_loss is required for BUY orders")
            if self.stop_loss >= self.reference_price:
                raise ValueError("stop_loss must be strictly below reference_price for BUY")
            if self.target_price is not None and self.target_price <= self.reference_price:
                raise ValueError("target_price must be strictly above reference_price for BUY")
        return self


class OrderResponse(BaseModel):
    """Paper order representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    competition_id: uuid.UUID
    portfolio_id: uuid.UUID
    decision_id: uuid.UUID | None = None
    symbol: str
    side: str
    order_type: str
    quantity: int
    limit_price: Decimal | None = None
    stop_loss: Decimal | None = None
    target_price: Decimal | None = None
    decision_date: date
    execution_date: date
    status: OrderStatus
    status_reason: str | None = None
    exit_reason: str | None = None
    created_at: datetime


class OrderFillResponse(BaseModel):
    """Executed fill representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    portfolio_id: uuid.UUID
    symbol: str
    side: str
    quantity: int
    raw_price: Decimal
    fill_price: Decimal
    slippage_amount: Decimal
    fee_amount: Decimal
    gross_value: Decimal
    net_cash_impact: Decimal
    fill_date: date
    fill_reason: str


class PositionResponse(BaseModel):
    """Position record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    portfolio_id: uuid.UUID
    symbol: str
    quantity: int
    avg_entry_price: Decimal
    entry_date: date
    stop_loss: Decimal | None = None
    target_price: Decimal | None = None
    entry_charges: Decimal
    last_mark_price: Decimal | None = None
    status: PositionStatus
    closed_at_date: date | None = None


class TradeResponse(BaseModel):
    """Closed round-trip trade record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    portfolio_id: uuid.UUID
    position_id: uuid.UUID | None = None
    symbol: str
    quantity: int
    entry_date: date
    exit_date: date
    entry_price: Decimal
    exit_price: Decimal
    gross_pnl: Decimal
    total_charges: Decimal
    net_pnl: Decimal
    exit_reason: str


class RiskCheckResponse(BaseModel):
    """Deterministic risk validation record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    portfolio_id: uuid.UUID
    order_id: uuid.UUID | None = None
    decision_id: uuid.UUID | None = None
    symbol: str
    side: str
    requested_qty: int | None = None
    approved_qty: int
    passed: bool
    rejection_reason: str | None = None
    checks_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class PortfolioSnapshotResponse(BaseModel):
    """Daily portfolio mark-to-market snapshot."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    portfolio_id: uuid.UUID
    snapshot_date: date
    cash_balance: Decimal
    positions_value: Decimal
    total_equity: Decimal
    unrealized_pnl: Decimal
    realized_pnl: Decimal
    daily_pnl: Decimal
    daily_return_pct: Decimal
    drawdown_pct: Decimal
    open_positions_count: int


class PortfolioInitResponse(BaseModel):
    """Response after initializing HUMAN/AI/BENCHMARK portfolios."""

    competition_id: uuid.UUID
    portfolios: list[PortfolioResponse]


class ProcessSessionRequest(BaseModel):
    """Request to execute pending orders and mark-to-market for a trade date."""

    trade_date: date


class ProcessSessionResponse(BaseModel):
    """Summary of session execution for a competition."""

    competition_id: uuid.UUID
    trade_date: date
    orders_filled: int
    orders_cancelled: int
    orders_expired: int
    orders_pending_data: int
    stops_or_targets_triggered: int
    splits_adjusted: int
    snapshots_written: int
