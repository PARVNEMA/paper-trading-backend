"""Async SQLAlchemy CRUD repository for the agents domain."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, func, select

from app.domains.agents.models import (
    AgentCallLog,
    AgentCandidateDecision,
    AgentRun,
)
from app.domains.trading.models import PortfolioOwnerType, TradingDecision

if TYPE_CHECKING:
    from datetime import date
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


class CRUDAgentRun:
    """Repository for ``AgentRun``, call logs, candidate debates, and blind-mode lookups."""

    async def get(self, db: AsyncSession, run_id: UUID) -> AgentRun | None:
        return await db.get(AgentRun, run_id)

    async def list_filtered(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID | None = None,
        status: str | None = None,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[AgentRun], int]:
        conditions: list[ColumnElement[bool]] = []
        if competition_id is not None:
            conditions.append(AgentRun.competition_id == competition_id)
        if status is not None:
            conditions.append(AgentRun.status == status)

        items_stmt = select(AgentRun).where(*conditions).order_by(AgentRun.created_at.desc()).offset(skip).limit(limit)
        count_stmt = select(func.count()).select_from(AgentRun).where(*conditions)

        items = list((await db.execute(items_stmt)).scalars().all())
        total = int((await db.execute(count_stmt)).scalar_one())
        return items, total

    async def get_call_logs(self, db: AsyncSession, run_id: UUID) -> list[AgentCallLog]:
        stmt = (
            select(AgentCallLog)
            .where(AgentCallLog.run_id == run_id)
            .order_by(AgentCallLog.created_at.asc(), AgentCallLog.node_name.asc())
        )
        return list((await db.execute(stmt)).scalars().all())

    async def get_candidate_decisions(self, db: AsyncSession, run_id: UUID) -> list[AgentCandidateDecision]:
        stmt = (
            select(AgentCandidateDecision)
            .where(AgentCandidateDecision.run_id == run_id)
            .order_by(AgentCandidateDecision.scanner_score.desc(), AgentCandidateDecision.symbol.asc())
        )
        return list((await db.execute(stmt)).scalars().all())

    async def get_latest_decision_for_owner(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID,
        execution_date: date,
        owner_type: PortfolioOwnerType,
    ) -> TradingDecision | None:
        stmt = (
            select(TradingDecision)
            .where(
                TradingDecision.competition_id == competition_id,
                TradingDecision.execution_date == execution_date,
                TradingDecision.owner_type == owner_type.value,
            )
            .order_by(TradingDecision.created_at.desc())
            .limit(1)
        )
        result = await db.execute(stmt)
        return result.scalars().first()


agent_run_crud = CRUDAgentRun()
