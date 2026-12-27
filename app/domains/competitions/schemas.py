"""Pydantic v2 schemas for competitions."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domains.competitions.models import CompetitionMode, CompetitionStatus


def _default_cost_config() -> dict[str, Any]:
    return {
        "model": "flat",
        "slippage_pct": "0.001",
        "flat_fee": "20.00",
    }


def _default_risk_config() -> dict[str, Any]:
    return {
        "risk_budget_pct": "0.005",
        "max_single_position_pct": "0.35",
        "max_daily_loss_pct": "0.02",
        "max_open_positions": 3,
        "max_new_orders_per_day": 5,
    }


class CompetitionBase(BaseModel):
    """Shared competition fields."""

    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    mode: CompetitionMode = CompetitionMode.LIVE
    starting_capital: Decimal = Field(default=Decimal("100000.00"), gt=Decimal("0"))
    cost_config_json: dict[str, Any] = Field(default_factory=_default_cost_config)
    risk_config_json: dict[str, Any] = Field(default_factory=_default_risk_config)
    blind_mode_enabled: bool = True


class CompetitionCreate(CompetitionBase):
    """Request payload for creating a competition."""

    status: CompetitionStatus = CompetitionStatus.ACTIVE


class CompetitionUpdate(BaseModel):
    """Partial update payload for a competition."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    blind_mode_enabled: bool | None = None
    status: CompetitionStatus | None = None
    cost_config_json: dict[str, Any] | None = None
    risk_config_json: dict[str, Any] | None = None


class CompetitionResponse(CompetitionBase):
    """API response schema for a competition."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: CompetitionStatus
    created_at: datetime
    updated_at: datetime
