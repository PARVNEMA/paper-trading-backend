"""SQLAlchemy ORM model for competitions (live vs replay isolation)."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, Boolean, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class CompetitionMode(StrEnum):
    """Execution mode for a competition."""

    LIVE = "LIVE"
    REPLAY = "REPLAY"


class CompetitionStatus(StrEnum):
    """Lifecycle status for a competition."""

    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    ARCHIVED = "ARCHIVED"


class Competition(TimestampMixin, Base):
    """Isolated paper-trading competition container.

    Every portfolio, snapshot, run, order, and decision is scoped to a
    ``competition_id``. Resetting creates a new competition rather than
    deleting history.
    """

    __tablename__ = "competitions"

    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    mode: Mapped[str] = mapped_column(String(20), nullable=False, default=CompetitionMode.LIVE.value, index=True)
    starting_capital: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("100000.00"))
    cost_config_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    risk_config_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    blind_mode_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=CompetitionStatus.ACTIVE.value, index=True)
