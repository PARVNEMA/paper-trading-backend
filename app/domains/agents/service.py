"""Framework-agnostic orchestration service for AI agent runs (Phase 4).

Coordinates:
- Frozen snapshot loading (``SnapshotAssetState`` + pinned ``SnapshotNewsItem``)
- Deterministic stock scanner (50 -> top N)
- LangGraph Bull-vs-Bear -> Judge -> Citation Validator workflow
- Blind-mode sealed ``TradingDecision`` creation for the competition's ``AI`` portfolio
- Zero ``fastapi`` imports; flushes only (controller commits once).
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.core.config import get_settings
from app.domains.agents.crud import agent_run_crud
from app.domains.agents.graph import DebateState, build_debate_graph
from app.domains.agents.llm_router import LLMRouter, RunBudget
from app.domains.agents.models import (
    AgentCallLog,
    AgentCandidateDecision,
    AgentRun,
    AgentRunStatus,
    ValidationStatus,
)
from app.domains.agents.nodes.sanitize import format_news_block
from app.domains.agents.scanner import rank_candidates
from app.domains.agents.schemas import (
    AgentCallLogResponse,
    AgentCandidateDecisionResponse,
    AgentRunDetailResponse,
    BlindDecisionRevealResponse,
    RevealedDecisionItem,
    SealedDecisionStatusResponse,
)
from app.domains.analysis.crud import snapshot_crud
from app.domains.analysis.exceptions import SnapshotNotFoundException
from app.domains.competitions.crud import competition_crud
from app.domains.competitions.exceptions import CompetitionNotFoundException
from app.domains.market_data.service import MarketDataService
from app.domains.system_events.crud import system_event_crud
from app.domains.system_events.models import EventSeverity
from app.domains.trading.models import (
    DecisionAction,
    DecisionStatus,
    OrderType,
    Portfolio,
    PortfolioOwnerType,
    TradingDecision,
)

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


def _deadline_utc_for_date(execution_date: date) -> datetime:
    settings = get_settings()
    tz = ZoneInfo(settings.MARKET_TIMEZONE)
    local_dt = datetime.combine(
        execution_date,
        time(hour=settings.HUMAN_DEADLINE_HOUR_IST, minute=settings.HUMAN_DEADLINE_MINUTE_IST),
        tzinfo=tz,
    )
    return local_dt.astimezone(UTC)


def _to_decimal_or_none(val: Any) -> Decimal | None:
    if val is None:
        return None
    try:
        return Decimal(str(val))
    except Exception:
        return None


def _build_market_context(asset_symbol: str, asset_close: Decimal | None, indicators: dict[str, Any]) -> str:
    return (
        f"symbol={asset_symbol}, close={asset_close}, "
        f"ema20={indicators.get('ema_20')}, ema50={indicators.get('ema_50')}, "
        f"rsi14={indicators.get('rsi_14')}, atr14={indicators.get('atr_14')}, "
        f"volume_ratio_20={indicators.get('volume_ratio_20')}"
    )


class AgentOrchestrator:
    """Runs the deterministic scanner + LangGraph debate pipeline against frozen snapshots."""

    async def execute_run(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID,
        snapshot_id: UUID,
        execution_date: date,
        max_candidates: int | None = None,
        use_cache: bool = True,
        dry_run: bool = False,
        llm_router: LLMRouter | None = None,
        ai_paused: bool | None = None,
    ) -> AgentRunDetailResponse:
        """Execute a full debate run and flush all records (caller commits)."""
        comp = await competition_crud.get(db, competition_id)
        if comp is None:
            raise CompetitionNotFoundException(str(competition_id))

        snapshot = await snapshot_crud.get(db, snapshot_id)
        if snapshot is None:
            raise SnapshotNotFoundException(str(snapshot_id))

        settings = get_settings()
        paused = settings.AI_PAUSED if ai_paused is None else ai_paused
        top_k = max_candidates or settings.SCANNER_MAX_CANDIDATES
        router = llm_router or LLMRouter(settings=settings)
        budget = RunBudget(
            max_calls=settings.MAX_LLM_CALLS_PER_RUN,
            max_tokens=settings.MAX_LLM_TOKENS_PER_RUN,
        )

        run = AgentRun(
            competition_id=competition_id,
            snapshot_id=snapshot_id,
            trade_date=snapshot.trade_date,
            execution_date=execution_date,
            status=AgentRunStatus.RUNNING.value,
            started_at=datetime.now(UTC),
        )
        db.add(run)
        await db.flush()

        # Respect global AI_PAUSED kill switch immediately.
        if paused:
            run.status = AgentRunStatus.PAUSED.value
            run.error_message = "AI_PAUSED kill switch is active"
            run.finished_at = datetime.now(UTC)
            await system_event_crud.record(
                db,
                event_type="AGENT_RUN_PAUSED",
                severity=EventSeverity.WARNING,
                source="agents",
                message="Agent run skipped because AI_PAUSED is true",
                details_json={"run_id": str(run.id), "competition_id": str(competition_id)},
            )
            await db.flush()
            return await self.get_run_detail(db, run=run)

        assets = await snapshot_crud.get_assets(db, snapshot_id)
        news_rows, _ = await snapshot_crud.list_snapshot_news(db, snapshot_id=snapshot_id, skip=0, limit=200)

        # Group pinned news items by linked symbol
        news_by_symbol: dict[str, list[dict[str, str]]] = {}
        global_news: list[dict[str, str]] = []
        valid_news_ids: list[str] = []

        for link_row, news_item in news_rows:
            nid = str(news_item.id)
            valid_news_ids.append(nid)
            entry = {
                "id": nid,
                "source_name": news_item.source_name,
                "published_at": news_item.published_at.isoformat() if news_item.published_at else "unknown",
                "title": news_item.title,
                "summary": news_item.summary or "",
            }
            global_news.append(entry)
            for sym in link_row.linked_symbols_json or []:
                news_by_symbol.setdefault(sym.upper(), []).append(entry)

        news_counts = {sym: len(items) for sym, items in news_by_symbol.items()}
        candidates = rank_candidates(assets, news_counts, max_candidates=top_k)
        run.candidates_json = [c.model_dump(mode="json") for c in candidates]
        assets_by_symbol = {a.symbol.upper(): a for a in assets}

        graph = build_debate_graph(
            llm_router=router,
            budget=budget,
            db=db,
            use_cache=use_cache,
            ai_paused=paused,
        )

        persisted_candidates: list[AgentCandidateDecision] = []
        had_degraded = False

        for cand in candidates:
            asset = assets_by_symbol[cand.symbol]
            sym_news = news_by_symbol.get(cand.symbol) or global_news[:5]
            news_block = format_news_block(sym_news)
            market_ctx = _build_market_context(cand.symbol, asset.close_price, asset.indicators_json or {})

            initial_state: DebateState = {
                "run_id": str(run.id),
                "snapshot_id": str(snapshot_id),
                "symbol": cand.symbol,
                "market_context": market_ctx,
                "news_block": news_block,
                "valid_news_ids": [item["id"] for item in sym_news],
                "errors": [],
                "call_logs": [],
            }

            result = await graph.ainvoke(
                initial_state,
                config={"configurable": {"thread_id": f"{run.id}:{cand.symbol}"}},
            )

            for raw_log in result.get("call_logs", []):
                db.add(
                    AgentCallLog(
                        run_id=run.id,
                        symbol=str(raw_log["symbol"]),
                        node_name=str(raw_log["node_name"]),
                        provider=str(raw_log["provider"]),
                        model=str(raw_log["model"]),
                        prompt_version=str(raw_log["prompt_version"]),
                        prompt_hash=str(raw_log["prompt_hash"]),
                        cache_hit=bool(raw_log["cache_hit"]),
                        tokens_in=int(raw_log["tokens_in"]),
                        tokens_out=int(raw_log["tokens_out"]),
                        latency_ms=int(raw_log["latency_ms"]),
                        status=str(raw_log["status"]),
                        error_message=raw_log.get("error_message"),
                    )
                )

            decision_dict: dict[str, Any] = result.get("decision") or {}
            validation_status = str(result.get("validation_status") or ValidationStatus.NO_TRADE.value)
            errors = list(result.get("errors") or [])
            if validation_status in {ValidationStatus.INVALID_EVIDENCE.value, ValidationStatus.SCHEMA_ERROR.value}:
                had_degraded = True

            cand_row = AgentCandidateDecision(
                run_id=run.id,
                symbol=cand.symbol,
                scanner_score=cand.score,
                action=str(decision_dict.get("action", "NO_TRADE")).upper(),
                confidence=Decimal(str(round(float(decision_dict.get("confidence", 0.0) or 0.0), 4))),
                thesis=str(decision_dict.get("thesis", "")),
                bull_case_json=dict(result.get("bull_case") or {}),
                bear_case_json=dict(result.get("bear_case") or {}),
                decision_json=decision_dict,
                cited_news_item_ids_json=[str(x) for x in (decision_dict.get("cited_news_item_ids") or [])],
                validation_status=validation_status,
                errors_json=errors,
                is_selected=False,
            )
            db.add(cand_row)
            persisted_candidates.append(cand_row)

        # Pick highest-confidence valid actionable candidate (BUY/SELL), else NO_TRADE.
        actionable = [
            c
            for c in persisted_candidates
            if c.validation_status == ValidationStatus.VALID.value and c.action in {"BUY", "SELL"}
        ]
        actionable.sort(key=lambda c: (-c.confidence, -c.scanner_score, c.symbol))

        selected: AgentCandidateDecision | None = actionable[0] if actionable else None
        if selected is not None:
            selected.is_selected = True
            run.selected_symbol = selected.symbol
            run.selected_action = selected.action
            if not dry_run:
                await MarketDataService().ensure_tracked_stock(db, selected.symbol, lookback_days=30)
        else:
            run.selected_symbol = None
            run.selected_action = DecisionAction.NO_TRADE.value

        run.llm_calls_count = budget.calls_used
        run.cache_hits_count = budget.cache_hits
        run.tokens_in_total = budget.tokens_in
        run.tokens_out_total = budget.tokens_out
        run.status = AgentRunStatus.DEGRADED.value if had_degraded else AgentRunStatus.COMPLETED.value
        run.finished_at = datetime.now(UTC)

        # Record sealed AI TradingDecision for the competition's AI portfolio (unless dry_run)
        if not dry_run:
            ai_portfolio_stmt = select(Portfolio).where(
                Portfolio.competition_id == competition_id,
                Portfolio.owner_type == PortfolioOwnerType.AI.value,
            )
            ai_portfolio = (await db.execute(ai_portfolio_stmt)).scalars().first()
            if ai_portfolio is not None:
                dec_status = DecisionStatus.SEALED.value if comp.blind_mode_enabled else DecisionStatus.SUBMITTED.value
                stop_loss = (
                    _to_decimal_or_none(selected.decision_json.get("stop_loss")) if selected is not None else None
                )
                target_price = (
                    _to_decimal_or_none(selected.decision_json.get("target_price")) if selected is not None else None
                )
                ai_decision = TradingDecision(
                    competition_id=competition_id,
                    portfolio_id=ai_portfolio.id,
                    owner_type=PortfolioOwnerType.AI.value,
                    symbol=selected.symbol if selected is not None else None,
                    action=selected.action if selected is not None else DecisionAction.NO_TRADE.value,
                    decision_date=snapshot.trade_date,
                    execution_date=execution_date,
                    submitted_at_utc=datetime.now(UTC),
                    deadline_utc=_deadline_utc_for_date(execution_date),
                    status=dec_status,
                    order_type=OrderType.MARKET_NEXT_OPEN.value,
                    stop_loss=stop_loss,
                    target_price=target_price,
                    thesis=selected.thesis if selected is not None else "No valid high-conviction candidate found.",
                    confidence=selected.confidence if selected is not None else Decimal("0.0000"),
                    market_snapshot_id=snapshot_id,
                    metadata_json={
                        "agent_run_id": str(run.id),
                        "snapshot_hash": snapshot.snapshot_hash,
                        "cited_news_item_ids": selected.cited_news_item_ids_json if selected is not None else [],
                        "validation_status": (
                            selected.validation_status if selected is not None else ValidationStatus.NO_TRADE.value
                        ),
                    },
                )
                db.add(ai_decision)
                await db.flush()
                run.decision_id = ai_decision.id

        await db.flush()
        logger.info(
            "Agent run %s finished: status=%s action=%s symbol=%s calls=%d cache_hits=%d",
            run.id,
            run.status,
            run.selected_action,
            run.selected_symbol,
            run.llm_calls_count,
            run.cache_hits_count,
        )
        return await self.get_run_detail(db, run=run)

    async def get_run_detail(self, db: AsyncSession, *, run: AgentRun) -> AgentRunDetailResponse:
        cands = await agent_run_crud.get_candidate_decisions(db, run.id)
        logs = await agent_run_crud.get_call_logs(db, run.id)
        return AgentRunDetailResponse(
            id=run.id,
            competition_id=run.competition_id,
            snapshot_id=run.snapshot_id,
            trade_date=run.trade_date,
            execution_date=run.execution_date,
            status=run.status,
            llm_calls_count=run.llm_calls_count,
            cache_hits_count=run.cache_hits_count,
            tokens_in_total=run.tokens_in_total,
            tokens_out_total=run.tokens_out_total,
            selected_symbol=run.selected_symbol,
            selected_action=run.selected_action,
            decision_id=run.decision_id,
            error_message=run.error_message,
            started_at=run.started_at,
            finished_at=run.finished_at,
            created_at=run.created_at,
            candidates_json=run.candidates_json or [],
            candidate_decisions=[AgentCandidateDecisionResponse.model_validate(c) for c in cands],
            call_logs=[AgentCallLogResponse.model_validate(log) for log in logs],
        )

    async def get_sealed_status(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID,
        execution_date: date,
    ) -> SealedDecisionStatusResponse:
        comp = await competition_crud.get(db, competition_id)
        if comp is None:
            raise CompetitionNotFoundException(str(competition_id))

        ai_dec = await agent_run_crud.get_latest_decision_for_owner(
            db,
            competition_id=competition_id,
            execution_date=execution_date,
            owner_type=PortfolioOwnerType.AI,
        )
        human_dec = await agent_run_crud.get_latest_decision_for_owner(
            db,
            competition_id=competition_id,
            execution_date=execution_date,
            owner_type=PortfolioOwnerType.HUMAN,
        )
        ai_decided = ai_dec is not None
        human_submitted = human_dec is not None
        sealed = bool(comp.blind_mode_enabled and ai_decided and not human_submitted)

        if sealed:
            message = "AI decided — submit your decision to reveal."
        elif not ai_decided:
            message = "AI has not decided yet for this session."
        else:
            message = "AI decision is available to view."

        return SealedDecisionStatusResponse(
            competition_id=competition_id,
            execution_date=execution_date,
            blind_mode_enabled=comp.blind_mode_enabled,
            ai_decided=ai_decided,
            human_submitted=human_submitted,
            sealed=sealed,
            message=message,
        )

    async def get_blind_decision(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID,
        execution_date: date,
    ) -> BlindDecisionRevealResponse:
        comp = await competition_crud.get(db, competition_id)
        if comp is None:
            raise CompetitionNotFoundException(str(competition_id))

        ai_dec = await agent_run_crud.get_latest_decision_for_owner(
            db,
            competition_id=competition_id,
            execution_date=execution_date,
            owner_type=PortfolioOwnerType.AI,
        )
        human_dec = await agent_run_crud.get_latest_decision_for_owner(
            db,
            competition_id=competition_id,
            execution_date=execution_date,
            owner_type=PortfolioOwnerType.HUMAN,
        )
        ai_decided = ai_dec is not None
        human_submitted = human_dec is not None
        sealed = bool(comp.blind_mode_enabled and ai_decided and not human_submitted)

        if not ai_decided:
            return BlindDecisionRevealResponse(
                competition_id=competition_id,
                execution_date=execution_date,
                blind_mode_enabled=comp.blind_mode_enabled,
                ai_decided=False,
                human_submitted=human_submitted,
                sealed=False,
                decision=None,
                message="AI has not decided yet for this session.",
            )

        if sealed:
            return BlindDecisionRevealResponse(
                competition_id=competition_id,
                execution_date=execution_date,
                blind_mode_enabled=comp.blind_mode_enabled,
                ai_decided=True,
                human_submitted=False,
                sealed=True,
                decision=None,
                message="AI decided — submit your decision to reveal.",
            )

        if ai_dec is None:
            raise ValueError("Expected AI decision to exist when not sealed")
        if ai_dec.status == DecisionStatus.SEALED.value:
            ai_dec.status = DecisionStatus.REVEALED.value
            await db.flush()

        return BlindDecisionRevealResponse(
            competition_id=competition_id,
            execution_date=execution_date,
            blind_mode_enabled=comp.blind_mode_enabled,
            ai_decided=True,
            human_submitted=human_submitted,
            sealed=False,
            decision=RevealedDecisionItem(
                id=ai_dec.id,
                symbol=ai_dec.symbol,
                action=ai_dec.action,
                status=ai_dec.status,
                confidence=ai_dec.confidence,
                thesis=ai_dec.thesis,
                stop_loss=ai_dec.stop_loss,
                target_price=ai_dec.target_price,
                market_snapshot_id=ai_dec.market_snapshot_id,
                metadata_json=ai_dec.metadata_json or {},
            ),
            message="AI decision revealed.",
        )


agent_orchestrator = AgentOrchestrator()
