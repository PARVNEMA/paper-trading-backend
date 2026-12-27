"""Pydantic v2 schemas for the historical replay domain."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field, model_validator


class ReplayMode(StrEnum):
    """Decision generation mode for historical replays."""

    RULE_BASED_BASELINE = "RULE_BASED_BASELINE"
    CACHED_LLM = "CACHED_LLM"
    LIVE_LLM = "LIVE_LLM"


class ReplayRunRequest(BaseModel):
    """Request to run a deterministic historical replay into an isolated REPLAY competition."""

    name: str = Field(min_length=1, max_length=120, default="Phase 2 Replay")
    start_date: date
    end_date: date
    symbols: list[str] = Field(min_length=1, max_length=50)
    benchmark_symbol: str = Field(default="NIFTYBEES.NS", max_length=32)
    starting_capital: Decimal = Field(default=Decimal("100000.00"), gt=Decimal("0"))
    mode: ReplayMode = ReplayMode.RULE_BASED_BASELINE

    @model_validator(mode="after")
    def validate_dates(self) -> ReplayRunRequest:
        if self.start_date > self.end_date:
            raise ValueError("start_date must be on or before end_date")
        return self


class ReplayPortfolioResult(BaseModel):
    """Final metrics for one portfolio after replay completion."""

    portfolio_id: uuid.UUID
    owner_type: str
    starting_capital: Decimal
    final_cash: Decimal
    positions_value: Decimal
    final_equity: Decimal
    total_return_pct: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    open_positions_count: int
    ledger_sum: Decimal
    ledger_reconciled: bool
    snapshots_count: int


class ReplayRunResponse(BaseModel):
    """Summary returned after running a historical replay."""

    competition_id: uuid.UUID
    mode: ReplayMode
    start_date: date
    end_date: date
    trading_days_processed: int
    total_orders_filled: int
    total_orders_cancelled: int
    total_orders_expired: int
    total_stops_or_targets: int
    total_splits_adjusted: int
    portfolios: list[ReplayPortfolioResult]
