"""Framework-agnostic orchestration service for AI agent runs (Phase 4).

Coordinates:
- Frozen snapshot loading (``SnapshotAssetState``)
- Deterministic stock scanner (50 -> top N)
- Trusted-domain web search tool for live stock news (no DB news storage)
- LangGraph Bull-vs-Bear -> Judge -> Citation Validator workflow
- Blind-mode sealed ``TradingDecision`` creation for the competition's ``AI`` portfolio
- Zero ``fastapi`` imports; flushes only (controller commits once).
"""

from __future__ import annotations

import asyncio
import logging
import time as monotonic_time
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.core.config import get_settings
from app.domains.agents.crud import agent_run_crud
from app.domains.agents.gemini_decision_service import GeminiDecisionService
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
    AgentEvaluateCallLog,
    AgentEvaluateResponse,
    AgentNewsTestResponse,
    AgentRunDetailResponse,
    BlindDecisionRevealResponse,
    RevealedDecisionItem,
    SealedDecisionStatusResponse,
)
from app.domains.agents.tools.web_search import StockNewsWebSearchTool
from app.domains.analysis.crud import snapshot_crud
from app.domains.analysis.exceptions import SnapshotNotFoundException
from app.domains.competitions.crud import competition_crud
from app.domains.competitions.exceptions import CompetitionNotFoundException
from app.domains.market_data.indicators import (
    compute_daily_window,
    compute_period_returns,
    format_daily_window,
    format_period_returns,
)
from app.domains.market_data.models import DataStatus
from app.domains.market_data.service import MarketDataService, build_default_provider
from app.domains.market_data.universe import NIFTY50_SEED, get_seed_stock
from app.domains.system_events.crud import system_event_crud
from app.domains.system_events.models import EventSeverity
from app.domains.trading.crud import portfolio_crud
from app.domains.trading.models import (
    DecisionAction,
    DecisionStatus,
    OrderSide,
    OrderType,
    Portfolio,
    PortfolioOwnerType,
    TradingDecision,
)
from app.domains.trading.service import execute_immediate_paper_order

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.domains.market_data.providers.yfinance_provider import YFinanceProvider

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


def _build_market_context(
    asset_symbol: str,
    asset_close: Decimal | None,
    indicators: dict[str, Any],
    *,
    data_status: str | None = None,
    warnings: list[str] | None = None,
    period_returns: dict[str, Any] | None = None,
) -> str:
    all_warnings: list[str] = []
    if warnings:
        all_warnings.extend(str(w) for w in warnings)
    ind_warnings = indicators.get("warnings")
    if isinstance(ind_warnings, list):
        all_warnings.extend(str(w) for w in ind_warnings)

    effective_returns = period_returns if period_returns is not None else indicators.get("period_returns")
    if isinstance(effective_returns, dict) and effective_returns:
        return (
            f"symbol={asset_symbol}, "
            f"data_status={data_status or 'UNKNOWN'}, "
            f"as_of_date={indicators.get('as_of_date')}, "
            f"close={asset_close}, "
            f"returns: {format_period_returns(effective_returns)}, "
            f"warnings={all_warnings}"
        )

    volume_ratio = indicators.get("volume_ratio")
    if volume_ratio is None:
        volume_ratio = indicators.get("volume_ratio_20")
    return (
        f"symbol={asset_symbol}, "
        f"data_status={data_status or 'UNKNOWN'}, "
        f"as_of_date={indicators.get('as_of_date')}, "
        f"candles_count={indicators.get('candles_count')}, "
        f"close={asset_close}, "
        f"ema20={indicators.get('ema_20')}, "
        f"ema50={indicators.get('ema_50')}, "
        f"rsi14={indicators.get('rsi_14')}, "
        f"atr14={indicators.get('atr_14')}, "
        f"volume_avg_20={indicators.get('volume_avg_20')}, "
        f"volume_ratio={volume_ratio}, "
        f"return_5d_pct={indicators.get('return_5d_pct')}, "
        f"return_20d_pct={indicators.get('return_20d_pct')}, "
        f"high_52w={indicators.get('high_52w')}, "
        f"low_52w={indicators.get('low_52w')}, "
        f"distance_to_52w_high_pct={indicators.get('distance_to_52w_high_pct')}, "
        f"distance_to_52w_low_pct={indicators.get('distance_to_52w_low_pct')}, "
        f"warnings={all_warnings}"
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
        web_search_tool: StockNewsWebSearchTool | None = None,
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
        search_tool = web_search_tool or StockNewsWebSearchTool(settings=settings)

        # Rank candidates deterministically from frozen snapshot indicators (no stored news).
        candidates = rank_candidates(assets, {}, max_candidates=top_k)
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
            search_results = await search_tool.search_for_symbol(cand.symbol)
            sym_news = search_tool.to_news_entries(search_results)
            news_block = format_news_block(sym_news)
            market_ctx = _build_market_context(
                cand.symbol,
                asset.close_price,
                asset.indicators_json or {},
                data_status=asset.data_status,
            )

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

    async def evaluate_symbol(
        self,
        db: AsyncSession,
        *,
        symbol: str,
        trade_date: date | None = None,
        candle_limit: int = 300,
        fetch_news: bool = True,
        use_cache: bool = False,
        llm_router: LLMRouter | None = None,
        decision_service: GeminiDecisionService | None = None,
        web_search_tool: StockNewsWebSearchTool | None = None,
        market_provider: YFinanceProvider | None = None,
        ai_paused: bool | None = None,
    ) -> AgentEvaluateResponse:
        """Run Bull/Bear debate + Gemini Decisions API judge with zero DB candle storage."""
        del candle_limit  # Kept for backward compatibility; live mode uses 1wk + 7d.
        normalized_symbol = symbol.strip().upper()
        now_utc = datetime.now(UTC)
        eval_date = trade_date or now_utc.date()

        settings = get_settings()
        paused = settings.AI_PAUSED if ai_paused is None else ai_paused
        router = llm_router or LLMRouter(settings=settings)
        judge_service = decision_service or GeminiDecisionService(settings=settings)
        provider = market_provider or build_default_provider()
        budget = RunBudget(
            max_calls=settings.MAX_LLM_CALLS_PER_RUN,
            max_tokens=settings.MAX_LLM_TOKENS_PER_RUN,
        )

        warnings: list[str] = []
        weekly_start = eval_date - timedelta(days=400)
        daily_start = eval_date - timedelta(days=10)
        weekly_map, daily_map = await asyncio.gather(
            provider.get_history([normalized_symbol], weekly_start, eval_date, interval="1wk"),
            provider.get_history([normalized_symbol], daily_start, eval_date, interval="1d"),
        )
        weekly_candles = weekly_map.get(normalized_symbol, [])
        daily_candles = daily_map.get(normalized_symbol, [])

        as_of_date, close_price, computed_returns = compute_period_returns(
            daily_candles=daily_candles,
            weekly_candles=weekly_candles,
        )
        period_returns_json: dict[str, dict[str, Any] | None] = {
            key: (val.model_dump(mode="json") if val is not None else None) for key, val in computed_returns.items()
        }
        period_returns_summary = format_period_returns(computed_returns) if computed_returns else ""
        context_meta: dict[str, Any] = {
            "as_of_date": as_of_date.isoformat() if as_of_date is not None else None,
        }

        if as_of_date is not None and close_price is not None:
            if as_of_date < eval_date:
                data_status = DataStatus.STALE.value
                warnings.append(
                    f"{normalized_symbol}: latest candle {as_of_date.isoformat()} "
                    f"older than {eval_date.isoformat()}"
                )
            else:
                data_status = DataStatus.FRESH.value
        else:
            data_status = DataStatus.PENDING_DATA.value
            warnings.append(
                f"{normalized_symbol}: no live price candles returned by provider as of {eval_date.isoformat()}"
            )

        if paused:
            return AgentEvaluateResponse(
                symbol=normalized_symbol,
                trade_date=eval_date,
                data_status=data_status,
                close_price=close_price,
                period_returns=period_returns_json,
                period_returns_summary=period_returns_summary,
                indicators=None,
                validation_status=ValidationStatus.NO_TRADE.value,
                errors=["AI_PAUSED kill switch is active"],
                warnings=warnings,
            )

        sym_news: list[dict[str, Any]] = []
        if fetch_news:
            search_tool = web_search_tool or StockNewsWebSearchTool(settings=settings)
            search_results = await search_tool.search_for_symbol(normalized_symbol)
            sym_news = search_tool.to_news_entries(search_results)
            if not sym_news:
                warnings.append(
                    f"{normalized_symbol}: web search returned 0 trusted news articles "
                    "(check network access or TRUSTED_NEWS_DOMAINS)"
                )
        news_block = format_news_block(sym_news)
        market_ctx = _build_market_context(
            normalized_symbol,
            close_price,
            context_meta,
            data_status=data_status,
            warnings=warnings,
            period_returns=period_returns_json,
        )

        graph = build_debate_graph(
            llm_router=router,
            budget=budget,
            db=db if use_cache else None,
            use_cache=use_cache,
            ai_paused=paused,
            decision_service=judge_service,
        )

        initial_state: DebateState = {
            "run_id": f"eval:{normalized_symbol}:{eval_date.isoformat()}",
            "snapshot_id": "stateless",
            "symbol": normalized_symbol,
            "data_status": data_status,
            "close_price": str(close_price) if close_price is not None else None,
            "market_context": market_ctx,
            "news_block": news_block,
            "valid_news_ids": [item["id"] for item in sym_news],
            "errors": [],
            "call_logs": [],
        }
        result = await graph.ainvoke(
            initial_state,
            config={"configurable": {"thread_id": f"eval:{normalized_symbol}"}},
        )

        call_logs = [
            AgentEvaluateCallLog(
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
            for raw_log in result.get("call_logs", [])
        ]

        return AgentEvaluateResponse(
            symbol=normalized_symbol,
            trade_date=eval_date,
            data_status=data_status,
            close_price=close_price,
            period_returns=period_returns_json,
            period_returns_summary=period_returns_summary,
            indicators=None,
            news_count=len(sym_news),
            news_items=sym_news,
            bull_case=dict(result.get("bull_case") or {}),
            bear_case=dict(result.get("bear_case") or {}),
            decision=dict(result.get("decision") or {}),
            decision_scores=result.get("decision_scores"),
            decision_probabilities=result.get("decision_probabilities"),
            validation_status=str(result.get("validation_status") or ValidationStatus.NO_TRADE.value),
            errors=list(result.get("errors") or []),
            warnings=warnings,
            call_logs=call_logs,
            llm_calls_count=budget.calls_used,
            cache_hits_count=budget.cache_hits,
            tokens_in_total=budget.tokens_in,
            tokens_out_total=budget.tokens_out,
        )

    async def scan_nifty50_stream(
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
        decision_service: GeminiDecisionService | None = None,
        web_search_tool: StockNewsWebSearchTool | None = None,
        market_provider: YFinanceProvider | None = None,
        market_service: MarketDataService | None = None,
        ai_paused: bool | None = None,
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """Stream one-by-one Decisions-API-only analysis for NIFTY 50 stocks.

        Zero pre-storage of all 50 stocks: candles are fetched live per stock,
        evaluated with 1d-7d + 1w/1m/3m/6m/8m/12m returns and up to ``news_limit``
        news items, and only persisted/tracked when the verdict is ``BUY``.
        When ``competition_id`` is provided and ``auto_execute=True``, BUY/SELL
        signals are also validated via ``RiskValidator`` and filled immediately
        against the competition's ``AI`` portfolio ledger.
        """
        started_perf = monotonic_time.perf_counter()
        settings = get_settings()
        paused = settings.AI_PAUSED if ai_paused is None else ai_paused
        eval_date = trade_date or datetime.now(UTC).date()
        effective_news_limit = max(1, min(news_limit, 5))

        comp = None
        ai_portfolio = None
        execute_enabled = bool(competition_id is not None and auto_execute)
        if execute_enabled and competition_id is not None:
            comp = await competition_crud.get(db, competition_id)
            if comp is None:
                raise CompetitionNotFoundException(str(competition_id))
            ai_portfolio = await portfolio_crud.get_by_competition_and_owner(
                db,
                competition_id=comp.id,
                owner_type=PortfolioOwnerType.AI.value,
            )
            if ai_portfolio is None:
                execute_enabled = False

        if symbols:
            target_items: list[tuple[str, str]] = []
            seen: set[str] = set()
            for raw in symbols:
                sym = raw.strip().upper()
                if not sym or sym in seen:
                    continue
                seen.add(sym)
                seed = get_seed_stock(sym)
                target_items.append((sym, seed.company_name if seed is not None else sym))
        else:
            target_items = [(s.symbol.upper(), s.company_name) for s in NIFTY50_SEED]

        if limit is not None and limit > 0:
            target_items = target_items[:limit]

        total = len(target_items)
        judge_service = decision_service or GeminiDecisionService(settings=settings)
        provider = market_provider or build_default_provider()
        search_tool = web_search_tool or StockNewsWebSearchTool(settings=settings)
        mkt_service = market_service or MarketDataService(provider=provider)

        yield (
            "scan_started",
            {
                "total": total,
                "trade_date": eval_date.isoformat(),
                "model": judge_service.model,
                "news_limit": effective_news_limit,
                "fetch_news": fetch_news,
                "persist_buys": persist_buys,
                "competition_id": str(competition_id) if competition_id is not None else None,
                "auto_execute": execute_enabled,
                "ai_starting_cash": str(ai_portfolio.current_cash) if ai_portfolio is not None else None,
                "ai_paused": paused,
            },
        )

        if paused:
            yield (
                "scan_completed",
                {
                    "total": total,
                    "processed": 0,
                    "buy_count": 0,
                    "hold_count": 0,
                    "sell_count": 0,
                    "no_trade_count": 0,
                    "error_count": 0,
                    "orders_filled": 0,
                    "orders_rejected": 0,
                    "orders_skipped": 0,
                    "executed_orders": [],
                    "ai_cash_remaining": str(ai_portfolio.current_cash) if ai_portfolio is not None else None,
                    "tracked_symbols": [],
                    "buys": [],
                    "elapsed_ms": int((monotonic_time.perf_counter() - started_perf) * 1000),
                    "message": "AI_PAUSED kill switch is active",
                },
            )
            return

        buy_count = 0
        hold_count = 0
        sell_count = 0
        no_trade_count = 0
        error_count = 0
        orders_filled = 0
        orders_rejected = 0
        orders_skipped = 0
        executed_orders: list[dict[str, Any]] = []
        tracked_symbols: list[str] = []
        buys: list[dict[str, Any]] = []
        processed = 0

        weekly_start = eval_date - timedelta(days=400)
        daily_start = eval_date - timedelta(days=14)

        for index, (symbol, company_name) in enumerate(target_items, start=1):
            yield (
                "stock_started",
                {
                    "symbol": symbol,
                    "company_name": company_name,
                    "index": index,
                    "total": total,
                },
            )

            try:
                weekly_map, daily_map = await asyncio.gather(
                    provider.get_history([symbol], weekly_start, eval_date, interval="1wk"),
                    provider.get_history([symbol], daily_start, eval_date, interval="1d"),
                )
                weekly_candles = weekly_map.get(symbol, [])
                daily_candles = daily_map.get(symbol, [])

                as_of_date, close_price, computed_returns = compute_period_returns(
                    daily_candles=daily_candles,
                    weekly_candles=weekly_candles,
                )
                daily_7d = compute_daily_window(daily_candles, days=7)
                period_returns_json: dict[str, dict[str, Any] | None] = {
                    key: (val.model_dump(mode="json") if val is not None else None)
                    for key, val in computed_returns.items()
                }
                if as_of_date is not None and close_price is not None:
                    data_status = DataStatus.STALE.value if as_of_date < eval_date else DataStatus.FRESH.value
                else:
                    data_status = DataStatus.PENDING_DATA.value

                yield (
                    "stock_data_ready",
                    {
                        "symbol": symbol,
                        "company_name": company_name,
                        "index": index,
                        "total": total,
                        "as_of_date": as_of_date.isoformat() if as_of_date is not None else None,
                        "close_price": str(close_price) if close_price is not None else None,
                        "data_status": data_status,
                        "period_returns": period_returns_json,
                        "daily_7d": daily_7d,
                    },
                )

                sym_news: list[dict[str, Any]] = []
                if fetch_news:
                    search_results = await search_tool.search_for_symbol(
                        symbol,
                        company_name=company_name,
                        max_results=effective_news_limit,
                    )
                    sym_news = search_tool.to_news_entries(search_results)[:effective_news_limit]

                news_block = format_news_block(sym_news)
                valid_news_ids = [str(item["id"]) for item in sym_news if item.get("id")]
                yield (
                    "stock_news_ready",
                    {
                        "symbol": symbol,
                        "index": index,
                        "total": total,
                        "news_count": len(sym_news),
                        "news_items": sym_news,
                    },
                )

                market_context = (
                    f"symbol={symbol}, "
                    f"company={company_name}, "
                    f"data_status={data_status}, "
                    f"as_of_date={as_of_date.isoformat() if as_of_date is not None else 'n/a'}, "
                    f"close={close_price}, "
                    f"period_returns: {format_period_returns(computed_returns) if computed_returns else 'n/a'}, "
                    f"last_7d_daily: {format_daily_window(daily_7d)}"
                )

                judge_result = await judge_service.judge_direct(
                    symbol=symbol,
                    market_context=market_context,
                    news_block=news_block,
                    valid_news_ids=valid_news_ids,
                    data_status=data_status,
                    close_price=close_price,
                )

                decision = judge_result.decision
                action = str(decision.get("action") or "NO_TRADE").upper()
                tracked = False

                if action == "BUY":
                    buy_count += 1
                    if persist_buys:
                        await mkt_service.ensure_tracked_stock(db, symbol, lookback_days=30)
                        await db.commit()
                        tracked = True
                        tracked_symbols.append(symbol)
                    buys.append(
                        {
                            "symbol": symbol,
                            "company_name": company_name,
                            "close_price": str(close_price) if close_price is not None else None,
                            "confidence": float(decision.get("confidence") or 0.0),
                            "stop_loss": decision.get("stop_loss"),
                            "target_price": decision.get("target_price"),
                            "thesis": decision.get("thesis"),
                            "tracked": tracked,
                        }
                    )
                elif action == "HOLD":
                    hold_count += 1
                elif action == "SELL":
                    sell_count += 1
                else:
                    no_trade_count += 1

                processed += 1
                yield (
                    "stock_decision",
                    {
                        "symbol": symbol,
                        "company_name": company_name,
                        "index": index,
                        "total": total,
                        "action": action,
                        "confidence": float(decision.get("confidence") or 0.0),
                        "thesis": decision.get("thesis"),
                        "close_price": str(close_price) if close_price is not None else None,
                        "stop_loss": decision.get("stop_loss"),
                        "target_price": decision.get("target_price"),
                        "decision_scores": judge_result.decision_scores,
                        "decision_probabilities": judge_result.decision_probabilities,
                        "status": judge_result.status,
                        "error_message": judge_result.error_message,
                        "tracked": tracked,
                        "tokens_in": judge_result.tokens_in,
                        "tokens_out": judge_result.tokens_out,
                        "latency_ms": judge_result.latency_ms,
                    },
                )

                if (
                    execute_enabled
                    and comp is not None
                    and ai_portfolio is not None
                    and action in ("BUY", "SELL")
                    and close_price is not None
                    and close_price > Decimal("0")
                ):
                    order_side = OrderSide.BUY if action == "BUY" else OrderSide.SELL
                    order_summary = await execute_immediate_paper_order(
                        db,
                        competition=comp,
                        portfolio_id=ai_portfolio.id,
                        symbol=symbol,
                        side=order_side,
                        fill_price_ref=close_price,
                        stop_loss=_to_decimal_or_none(decision.get("stop_loss")),
                        target_price=_to_decimal_or_none(decision.get("target_price")),
                        trade_date=eval_date,
                    )
                    await db.commit()
                    order_status = str(order_summary.get("status") or "")
                    if order_status == "FILLED":
                        orders_filled += 1
                    elif order_status == "REJECTED":
                        orders_rejected += 1
                    else:
                        orders_skipped += 1
                    executed_orders.append(dict(order_summary))
                    yield ("stock_order", dict(order_summary))
            except Exception as exc:
                await db.rollback()
                error_count += 1
                processed += 1
                logger.warning("NIFTY 50 SSE scan failed for %s: %s", symbol, exc)
                yield (
                    "stock_error",
                    {
                        "symbol": symbol,
                        "company_name": company_name,
                        "index": index,
                        "total": total,
                        "error": str(exc),
                    },
                )

        ai_cash_remaining: str | None = None
        if ai_portfolio is not None:
            refreshed_portfolio = await portfolio_crud.get(db, ai_portfolio.id)
            if refreshed_portfolio is not None:
                ai_cash_remaining = str(refreshed_portfolio.current_cash)

        yield (
            "scan_completed",
            {
                "total": total,
                "processed": processed,
                "buy_count": buy_count,
                "hold_count": hold_count,
                "sell_count": sell_count,
                "no_trade_count": no_trade_count,
                "error_count": error_count,
                "orders_filled": orders_filled,
                "orders_rejected": orders_rejected,
                "orders_skipped": orders_skipped,
                "executed_orders": executed_orders,
                "ai_cash_remaining": ai_cash_remaining,
                "tracked_symbols": tracked_symbols,
                "buys": buys,
                "elapsed_ms": int((monotonic_time.perf_counter() - started_perf) * 1000),
            },
        )

    async def test_news_search(
        self,
        *,
        symbol: str,
        company_name: str | None = None,
        max_results: int | None = None,
        web_search_tool: StockNewsWebSearchTool | None = None,
    ) -> AgentNewsTestResponse:
        """Run the AI news search tool directly and return raw/filtered diagnostics."""
        normalized_symbol = symbol.strip().upper()
        search_tool = web_search_tool or StockNewsWebSearchTool(settings=get_settings())
        diag = await search_tool.search_for_symbol_with_diagnostics(
            normalized_symbol,
            company_name=company_name,
            max_results=max_results,
        )
        return AgentNewsTestResponse(
            symbol=normalized_symbol,
            query=diag.query,
            scoped_query=diag.scoped_query,
            enabled=diag.enabled,
            trusted_domains=diag.trusted_domains,
            raw_count=diag.raw_count,
            filtered_out_count=diag.filtered_out_count,
            filtered_out_sample=diag.filtered_out_sample,
            accepted_count=diag.accepted_count,
            articles=[item.model_dump(mode="json") for item in diag.results],
            error=diag.error,
        )


agent_orchestrator = AgentOrchestrator()
