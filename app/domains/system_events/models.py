"""SQLAlchemy ORM model for audit/health system events."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, DateTime, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class EventSeverity(StrEnum):
    """Severity levels for system events."""

    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class SystemEvent(TimestampMixin, Base):
    """Persistent log of operational events, data outages, and circuit-breaker trips."""

    __tablename__ = "system_events"
    __table_args__ = (
        Index("ix_system_events_source_occurred", "source", "occurred_at"),
        Index("ix_system_events_symbol_occurred", "symbol", "occurred_at"),
    )

    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default=EventSeverity.INFO.value, index=True)
    source: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    symbol: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
