"""Integration tests for Phase 4 end-to-end LangGraph run, caching replay, and blind mode."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from app.domains.agents.llm_router import LLMRouter, RawLLMResult
from app.domains.agents.models import AgentRunStatus, ValidationStatus
from app.domains.agents.service import agent_orchestrator
from app.domains.analysis.service import snapshot_builder
from app.domains.competitions.models import Competition, CompetitionMode
from app.domains.market_data.models import MarketCandle, Stock
from app.domains.news.models import NewsEntityLink, NewsItem
from app.domains.trading.models import (
    DecisionAction,
    DecisionStatus,
    Portfolio,
    PortfolioOwnerType,
    TradingDecision,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class ScriptedDebateProvider:
    """Fake LLM provider that responds based on prompt schema (CaseArgument vs AgentDecisionOutput)."""

    def __init__(self, *, news_id: str, hallucinate: bool = False) -> None:
        self.name = "gemini"
        self.model = "gemini-2.5-flash"
        self._news_id = news_id
        self._hallucinate = hallucinate
        self.calls = 0

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> RawLLMResult:
        self.calls += 1
        if "AgentDecisionOutput" in system_prompt:
            cited = ["00000000-0000-0000-0000-00000000dead"] if self._hallucinate else [self._news_id]
            payload = {
                "symbol": "TCS.NS",
                "action": "BUY",
                "thesis": "Strong momentum and positive earnings news catalyst.",
                "bull_arguments": ["EMA20 above EMA50", "Positive order book news"],
                "bear_arguments": ["Moderate valuation risk"],
                "invalidating_conditions": ["Close below 3900"],
                "cited_news_item_ids": cited,
                "entry_rule": "NEXT_SESSION_OPEN",
                "stop_loss": "3900.00",
                "target_price": "4250.00",
                "confidence": 0.78,
                "uncertainties": ["Broad market volatility"],
            }
        else:
            payload = {
                "points": ["Evidence-backed point for TCS.NS"],
                "cited_news_item_ids": [self._news_id],
            }
        return RawLLMResult(text=json.dumps(payload), tokens_in=120, tokens_out=45)


async def _seed_competition_and_snapshot(db: AsyncSession) -> tuple[Competition, Portfolio, Portfolio, str, str]:
    comp = Competition(
        name="Phase 4 Test Comp",
        mode=CompetitionMode.LIVE.value,
        starting_capital=Decimal("100000.00"),
        blind_mode_enabled=True,
    )
    db.add(comp)
    await db.flush()

    human_p = Portfolio(
        competition_id=comp.id,
        owner_type=PortfolioOwnerType.HUMAN.value,
        name="Human",
        starting_capital=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
    )
    ai_p = Portfolio(
        competition_id=comp.id,
        owner_type=PortfolioOwnerType.AI.value,
        name="AI",
        starting_capital=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
    )
    db.add_all([human_p, ai_p])

    stock = Stock(symbol="TCS.NS", company_name="Tata Consultancy Services", sector="IT", is_active=True)
    db.add(stock)
    await db.flush()

    cutoff = datetime(2026, 12, 24, 16, 0, tzinfo=UTC)
    for idx in range(25):
        c_date = date(2026, 11, 25) + timedelta(days=idx)
        base_price = Decimal("3900") + Decimal(idx * 6)
        db.add(
            MarketCandle(
                provider="yfinance",
                symbol="TCS.NS",
                interval="1d",
                candle_date=c_date,
                open_price=base_price,
                high_price=base_price + Decimal("20"),
                low_price=base_price - Decimal("10"),
                close_price=base_price + Decimal("10"),
                volume=1000000 + idx * 50000,
                is_valid=True,
                fetched_at=cutoff - timedelta(hours=1),
            )
        )

    news = NewsItem(
        source_name="TestWire",
        source_url="https://example.com/rss",
        article_url="https://example.com/tcs-wins-deal",
        title="TCS wins major banking transformation deal",
        summary="Multi-year deal boosts FY27 revenue visibility.",
        published_at=cutoff - timedelta(hours=2),
        fetched_at=cutoff - timedelta(hours=1),
        content_hash="abc123",
    )
    db.add(news)
    await db.flush()

    db.add(
        NewsEntityLink(
            news_item_id=news.id,
            symbol="TCS.NS",
            match_method="SYMBOL_EXACT",
            confidence=Decimal("1.0000"),
        )
    )
    await db.flush()

    snapshot = await snapshot_builder.build_snapshot(
        db,
        competition_id=comp.id,
        trade_date=date(2026, 12, 24),
        cutoff_utc=cutoff,
        symbols=["TCS.NS"],
    )
    await db.commit()
    return comp, human_p, ai_p, str(snapshot.id), str(news.id)


@pytest.mark.asyncio
async def test_end_to_end_agent_run_caching_and_blind_mode(db_session: AsyncSession) -> None:
    import uuid

    comp, human_p, _ai_p, snapshot_id_str, news_id = await _seed_competition_and_snapshot(db_session)
    snapshot_id = uuid.UUID(snapshot_id_str)
    exec_date = date(2026, 12, 25)

    fake_provider = ScriptedDebateProvider(news_id=news_id)
    router = LLMRouter(providers=[fake_provider])

    # 1. First run invokes fake LLM for Bull, Bear, and Judge (3 live calls)
    run1 = await agent_orchestrator.execute_run(
        db_session,
        competition_id=comp.id,
        snapshot_id=snapshot_id,
        execution_date=exec_date,
        max_candidates=3,
        use_cache=True,
        llm_router=router,
        ai_paused=False,
    )
    await db_session.commit()

    assert run1.status == AgentRunStatus.COMPLETED.value
    assert run1.selected_symbol == "TCS.NS"
    assert run1.selected_action == DecisionAction.BUY.value
    assert run1.llm_calls_count == 3
    assert run1.cache_hits_count == 0
    assert run1.decision_id is not None
    assert fake_provider.calls == 3
    assert len(run1.call_logs) == 3

    # 2. Blind mode keeps AI decision SEALED before human submits
    sealed_before = await agent_orchestrator.get_blind_decision(
        db_session, competition_id=comp.id, execution_date=exec_date
    )
    assert sealed_before.ai_decided is True
    assert sealed_before.human_submitted is False
    assert sealed_before.sealed is True
    assert sealed_before.decision is None

    # 3. Once human submits, AI decision reveals cleanly
    human_dec = TradingDecision(
        competition_id=comp.id,
        portfolio_id=human_p.id,
        owner_type=PortfolioOwnerType.HUMAN.value,
        symbol="TCS.NS",
        action=DecisionAction.HOLD.value,
        decision_date=date(2026, 12, 24),
        execution_date=exec_date,
        submitted_at_utc=datetime(2026, 12, 25, 3, 0, tzinfo=UTC),
        deadline_utc=datetime(2026, 12, 25, 3, 30, tzinfo=UTC),
        status=DecisionStatus.SUBMITTED.value,
    )
    db_session.add(human_dec)
    await db_session.commit()

    revealed = await agent_orchestrator.get_blind_decision(db_session, competition_id=comp.id, execution_date=exec_date)
    await db_session.commit()
    assert revealed.sealed is False
    assert revealed.decision is not None
    assert revealed.decision.symbol == "TCS.NS"
    assert revealed.decision.action == DecisionAction.BUY.value
    assert revealed.decision.status == DecisionStatus.REVEALED.value

    # 4. Replay run hits cache with 0 live LLM calls
    run2 = await agent_orchestrator.execute_run(
        db_session,
        competition_id=comp.id,
        snapshot_id=snapshot_id,
        execution_date=exec_date,
        max_candidates=3,
        use_cache=True,
        dry_run=True,
        llm_router=router,
        ai_paused=False,
    )
    await db_session.commit()

    assert run2.status == AgentRunStatus.COMPLETED.value
    assert run2.selected_symbol == "TCS.NS"
    assert run2.selected_action == DecisionAction.BUY.value
    assert run2.llm_calls_count == 0
    assert run2.cache_hits_count == 3
    assert fake_provider.calls == 3  # Zero new LLM calls!


@pytest.mark.asyncio
async def test_hallucinated_citation_degrades_run_to_no_trade(db_session: AsyncSession) -> None:
    import uuid

    comp, _human_p, _ai_p, snapshot_id_str, news_id = await _seed_competition_and_snapshot(db_session)
    snapshot_id = uuid.UUID(snapshot_id_str)
    exec_date = date(2026, 12, 26)

    fake_provider = ScriptedDebateProvider(news_id=news_id, hallucinate=True)
    router = LLMRouter(providers=[fake_provider])

    run = await agent_orchestrator.execute_run(
        db_session,
        competition_id=comp.id,
        snapshot_id=snapshot_id,
        execution_date=exec_date,
        use_cache=False,
        llm_router=router,
        ai_paused=False,
    )
    await db_session.commit()

    assert run.status == AgentRunStatus.DEGRADED.value
    assert run.selected_action == DecisionAction.NO_TRADE.value
    assert run.selected_symbol is None
    assert run.candidate_decisions[0].validation_status == ValidationStatus.INVALID_EVIDENCE.value
