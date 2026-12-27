"""Pydantic v2 schemas for system events."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domains.system_events.models import EventSeverity


class SystemEventCreate(BaseModel):
    """Payload for recording a new system event."""

    event_type: str = Field(..., min_length=1, max_length=80)
    severity: EventSeverity = EventSeverity.INFO
    source: str = Field(..., min_length=1, max_length=80)
    symbol: str | None = Field(default=None, max_length=32)
    message: str = Field(..., min_length=1)
    details_json: dict[str, Any] | None = None
    occurred_at: datetime | None = None


class SystemEventResponse(BaseModel):
    """API representation of a system event."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_type: str
    severity: str
    source: str
    symbol: str | None
    message: str
    details_json: dict[str, Any] | None
    occurred_at: datetime
    created_at: datetime


class SystemEventListResponse(BaseModel):
    """Paginated list of system events."""

    items: list[SystemEventResponse]
    total: int
