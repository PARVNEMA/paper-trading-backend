"""Business orchestration & single transaction boundary for the agents domain."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from app.domains.agents.crud import agent_run_crud
from app.domains.agents.exceptions import AgentRunNotFoundException
from app.domains.agents.service import agent_orchestrator

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from datetime import date
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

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


class AgentController:
    """Owns the single ``db.commit()`` boundary for agent run and reveal operations."""

    async def trigger_run(
        self,
        db: AsyncSession,
        *,
        payload: AgentRunRequest,
    ) -> AgentRunDetailResponse:
        detail = await agent_orchestrator.execute_run(
            db,
            competition_id=payload.competition_id,
            snapshot_id=payload.snapshot_id,
            execution_date=payload.execution_date,
            max_candidates=payload.max_candidates,
            use_cache=payload.use_cache,
            dry_run=payload.dry_run,
        )
        await db.commit()
        return detail

    async def list_runs(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID | None = None,
        status: str | None = None,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[AgentRunResponse], int]:
        from app.domains.agents.schemas import AgentRunResponse

        items, total = await agent_run_crud.list_filtered(
            db,
            competition_id=competition_id,
            status=status,
            skip=skip,
            limit=limit,
        )
        return [AgentRunResponse.model_validate(item) for item in items], total

    async def get_run(self, db: AsyncSession, *, run_id: UUID) -> AgentRunDetailResponse:
        run = await agent_run_crud.get(db, run_id)
        if run is None:
            raise AgentRunNotFoundException(str(run_id))
        return await agent_orchestrator.get_run_detail(db, run=run)

    async def get_sealed_status(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID,
        execution_date: date,
    ) -> SealedDecisionStatusResponse:
        return await agent_orchestrator.get_sealed_status(
            db,
            competition_id=competition_id,
            execution_date=execution_date,
        )

    async def get_blind_decision(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID,
        execution_date: date,
    ) -> BlindDecisionRevealResponse:
        result = await agent_orchestrator.get_blind_decision(
            db,
            competition_id=competition_id,
            execution_date=execution_date,
        )
        await db.commit()
        return result

    async def evaluate_symbol(
        self,
        db: AsyncSession,
        *,
        payload: AgentEvaluateRequest,
    ) -> AgentEvaluateResponse:
        result = await agent_orchestrator.evaluate_symbol(
            db,
            symbol=payload.symbol,
            trade_date=payload.trade_date,
            candle_limit=payload.candle_limit,
            fetch_news=payload.fetch_news,
            use_cache=payload.use_cache,
        )
        if payload.use_cache:
            await db.commit()
        return result

    async def test_news_search(
        self,
        *,
        symbol: str,
        company_name: str | None = None,
        max_results: int | None = None,
    ) -> AgentNewsTestResponse:
        return await agent_orchestrator.test_news_search(
            symbol=symbol,
            company_name=company_name,
            max_results=max_results,
        )

    async def stream_nifty50_scan(
        self,
        db: AsyncSession,
        *,
        symbols: list[str] | None = None,
        limit: int | None = None,
        fetch_news: bool = True,
        news_limit: int = 3,
        persist_buys: bool = True,
        competition_id: UUID | None = None,
        auto_execute: bool = True,
        trade_date: date | None = None,
    ) -> AsyncIterator[str]:
        """Yield SSE-formatted frames for the live NIFTY 50 Decisions API scan."""
        async for event_name, payload in agent_orchestrator.scan_nifty50_stream(
            db,
            symbols=symbols,
            limit=limit,
            fetch_news=fetch_news,
            news_limit=news_limit,
            persist_buys=persist_buys,
            competition_id=competition_id,
            auto_execute=auto_execute,
            trade_date=trade_date,
        ):
            encoded = json.dumps(payload, default=str)
            yield f"event: {event_name}\ndata: {encoded}\n\n"


agent_controller = AgentController()
