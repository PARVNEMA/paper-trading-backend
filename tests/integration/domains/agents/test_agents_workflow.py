"""Integration tests for the LangGraph + Gemini Decisions API agent run workflow."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from app.domains.agents.gemini_decision_service import GeminiDecisionService
from app.domains.agents.models import AgentRunStatus, ValidationStatus
from app.domains.agents.service import agent_orchestrator
from app.domains.agents.tools.web_search import StockNewsWebSearchTool
from app.domains.analysis.service import snapshot_builder
from app.domains.competitions.models import Competition, CompetitionMode
from app.domains.market_data.models import MarketCandle, Stock
from app.domains.trading.models import (
    DecisionAction,
    DecisionStatus,
    Portfolio,
    PortfolioOwnerType,
    TradingDecision,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class FakeWebSearchProvider:
    """In-memory web search provider returning deterministic trusted-domain results."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.calls = 0

    async def search(
        self,
        *,
        query: str,
        max_results: int,
        timeout_seconds: float,
    ) -> list[dict[str, str]]:
        self.calls += 1
        return [
            {
                "title": "TCS wins major banking transformation deal",
                "url": self.url,
                "snippet": "Multi-year deal boosts FY27 revenue visibility.",
            },
            {
                "title": "Unverified blog post should be filtered",
                "url": "https://untrusted-blog.example.com/tcs-rumor",
                "snippet": "Should never reach the judge.",
            },
        ]


class FakeDecisionsTransport:
    """In-memory Gemini Decisions API transport returning deterministic rubric answers."""

    def __init__(self, *, verdict: str = "buy") -> None:
        self.verdict = verdict
        self.calls = 0

    async def post_decision(
        self,
        *,
        url: str,
        headers: dict[str, str],
        payload: dict[str, object],
        timeout_seconds: float,
    ) -> dict[str, object]:
        del url, headers, payload, timeout_seconds
        self.calls += 1
        if self.verdict == "buy":
            probs = {"buy": 0.78, "hold": 0.14, "sell": 0.04, "insufficient_data": 0.04}
            setup_score = 3.6
            red_flag = 0.05
        else:
            probs = {"buy": 0.08, "hold": 0.12, "sell": 0.05, "insufficient_data": 0.75}
            setup_score = 1.2
            red_flag = 0.65
        return {
            "answers": {
                "has_red_flags": {"type": "noul", "noul": red_flag, "confidence": 0.9},
                "violates_strategy_rules": {"type": "noul", "noul": 0.05, "confidence": 0.95},
                "trend_aligned": {"type": "noul", "noul": 0.85, "confidence": 0.85},
                "news_sentiment": {"type": "score", "score": 3.3, "confidence": 0.8},
                "setup_quality": {"type": "score", "score": setup_score, "confidence": 0.85},
                "risk_reward_clarity": {"type": "score", "score": 2.4, "confidence": 0.8},
                "verdict": {
                    "type": "choice",
                    "choice": self.verdict,
                    "probabilities": probs,
                    "confidence": probs[self.verdict],
                },
            },
            "usage": {"total_input_tokens": 300, "total_output_tokens": 0, "total_tokens": 300},
        }


async def _seed_competition_and_snapshot(db: AsyncSession) -> tuple[Competition, Portfolio, str, str]:
    comp = Competition(
        name="Gemini Decisions Test Comp",
        mode=CompetitionMode.LIVE.value,
        starting_capital=Decimal("100000.00"),
    )
    db.add(comp)
    await db.flush()

    ai_p = Portfolio(
        competition_id=comp.id,
        owner_type=PortfolioOwnerType.AI.value,
        name="AI",
        starting_capital=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
    )
    db.add(ai_p)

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

    snapshot = await snapshot_builder.build_snapshot(
        db,
        competition_id=comp.id,
        trade_date=date(2026, 12, 24),
        cutoff_utc=cutoff,
        symbols=["TCS.NS"],
    )
    await db.commit()
    article_url = "https://www.moneycontrol.com/news/business/tcs-wins-major-deal.html"
    return comp, ai_p, str(snapshot.id), article_url


@pytest.mark.asyncio
async def test_end_to_end_gemini_decisions_langgraph_run(db_session: AsyncSession) -> None:
    comp, _ai_p, snapshot_id_str, article_url = await _seed_competition_and_snapshot(db_session)
    snapshot_id = uuid.UUID(snapshot_id_str)
    exec_date = date(2026, 12, 25)

    transport = FakeDecisionsTransport(verdict="buy")
    decision_service = GeminiDecisionService(api_key="test-key", transport=transport)
    search_provider = FakeWebSearchProvider(url=article_url)
    search_tool = StockNewsWebSearchTool(provider=search_provider)

    run = await agent_orchestrator.execute_run(
        db_session,
        competition_id=comp.id,
        snapshot_id=snapshot_id,
        execution_date=exec_date,
        max_candidates=3,
        decision_service=decision_service,
        web_search_tool=search_tool,
        ai_paused=False,
    )
    await db_session.commit()

    assert run.status == AgentRunStatus.COMPLETED.value
    assert run.selected_symbol == "TCS.NS"
    assert run.selected_action == DecisionAction.BUY.value
    assert run.llm_calls_count == 1
    assert run.cache_hits_count == 0
    assert run.decision_id is not None
    assert transport.calls == 1
    assert search_provider.calls == 1
    assert len(run.call_logs) == 1
    assert run.call_logs[0].node_name == "judge"

    # AI decision is submitted directly (no blind-mode sealing)
    saved_dec = await db_session.get(TradingDecision, run.decision_id)
    assert saved_dec is not None
    assert saved_dec.status == DecisionStatus.SUBMITTED.value
    assert saved_dec.symbol == "TCS.NS"
    assert saved_dec.action == DecisionAction.BUY.value


@pytest.mark.asyncio
async def test_low_confidence_or_red_flag_degrades_to_no_trade(db_session: AsyncSession) -> None:
    comp, _ai_p, snapshot_id_str, article_url = await _seed_competition_and_snapshot(db_session)
    snapshot_id = uuid.UUID(snapshot_id_str)
    exec_date = date(2026, 12, 26)

    transport = FakeDecisionsTransport(verdict="insufficient_data")
    decision_service = GeminiDecisionService(api_key="test-key", transport=transport)
    search_tool = StockNewsWebSearchTool(provider=FakeWebSearchProvider(url=article_url))

    run = await agent_orchestrator.execute_run(
        db_session,
        competition_id=comp.id,
        snapshot_id=snapshot_id,
        execution_date=exec_date,
        decision_service=decision_service,
        web_search_tool=search_tool,
        ai_paused=False,
    )
    await db_session.commit()

    assert run.status == AgentRunStatus.COMPLETED.value
    assert run.selected_action == DecisionAction.NO_TRADE.value
    assert run.selected_symbol is None
    assert run.candidate_decisions[0].validation_status == ValidationStatus.NO_TRADE.value
