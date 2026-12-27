"""Async CRUD repository for system events."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.system_events.models import EventSeverity, SystemEvent
from app.domains.system_events.schemas import SystemEventCreate


class CRUDSystemEvent:
    """Repository for appending and querying operational ``SystemEvent`` rows."""

    async def record(
        self,
        db: AsyncSession,
        *,
        event_type: str,
        severity: EventSeverity,
        source: str,
        message: str,
        symbol: str | None = None,
        details_json: dict[str, Any] | None = None,
        occurred_at: datetime | None = None,
        commit: bool = False,
    ) -> SystemEvent:
        """Append a system event (flushes by default for atomic caller-managed commits)."""
        event = SystemEvent(
            event_type=event_type,
            severity=severity.value,
            source=source,
            symbol=symbol,
            message=message,
            details_json=details_json,
            occurred_at=occurred_at or datetime.now(UTC),
        )
        db.add(event)
        if commit:
            await db.commit()
            await db.refresh(event)
        else:
            await db.flush()
        return event

    async def create_from_schema(
        self,
        db: AsyncSession,
        *,
        obj_in: SystemEventCreate,
        commit: bool = False,
    ) -> SystemEvent:
        """Record an event from a ``SystemEventCreate`` payload."""
        return await self.record(
            db,
            event_type=obj_in.event_type,
            severity=obj_in.severity,
            source=obj_in.source,
            message=obj_in.message,
            symbol=obj_in.symbol,
            details_json=obj_in.details_json,
            occurred_at=obj_in.occurred_at,
            commit=commit,
        )

    async def list_recent(
        self,
        db: AsyncSession,
        *,
        source: str | None = None,
        symbol: str | None = None,
        severity: EventSeverity | None = None,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[SystemEvent], int]:
        """List recent system events with optional filters."""
        stmt = select(SystemEvent)
        count_stmt = select(func.count()).select_from(SystemEvent)

        if source is not None:
            stmt = stmt.where(SystemEvent.source == source)
            count_stmt = count_stmt.where(SystemEvent.source == source)
        if symbol is not None:
            stmt = stmt.where(SystemEvent.symbol == symbol)
            count_stmt = count_stmt.where(SystemEvent.symbol == symbol)
        if severity is not None:
            stmt = stmt.where(SystemEvent.severity == severity.value)
            count_stmt = count_stmt.where(SystemEvent.severity == severity.value)

        stmt = stmt.order_by(SystemEvent.occurred_at.desc()).offset(skip).limit(limit)
        items = list((await db.execute(stmt)).scalars().all())
        total = (await db.execute(count_stmt)).scalar_one()
        return items, total


system_event_crud = CRUDSystemEvent()
