"""Integration and service tests for SSE NIFTY 50 Gemini Decisions API scan."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from app.domains.agents.gemini_decision_service import GeminiDecisionService
from app.domains.agents.service import agent_orchestrator
from app.domains.agents.tools.web_search import StockNewsWebSearchTool
from app.domains.market_data.providers.base import CandleData

if TYPE_CHECKING:
    from httpx import AsyncClient
    from sqlalchemy.ext.asyncio import AsyncSession


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_line = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data_line = line.removeprefix("data:").strip()
        if event_name and data_line:
            events.append((event_name, json.loads(data_line)))
    return events


def _make_candles(symbol: str, end_date: date, count: int) -> list[CandleData]:
    start = end_date - timedelta(days=count - 1)
    out: list[CandleData] = []
    for i in range(count):
        base = Decimal("1000") + Decimal(i)
        out.append(
            CandleData(
                symbol=symbol,
                candle_date=start + timedelta(days=i),
                open_price=base,
                high_price=base + Decimal("10"),
                low_price=base - Decimal("5"),
                close_price=base + Decimal("5"),
                adj_close=base + Decimal("5"),
                volume=100_000,
            )
        )
    return out


class _FakeMarketProvider:
    provider_name = "fake_yf"

    def __init__(self, *, fail_symbol: str | None = None) -> None:
        self.fail_symbol = fail_symbol

    async def get_history(
        self,
        symbols: list[str],
        start_date: date,
        end_date: date,
        interval: str = "1d",
    ) -> dict[str, list[CandleData]]:
        del start_date
        sym = symbols[0]
        if self.fail_symbol and sym == self.fail_symbol:
            raise RuntimeError("provider boom")
        count = 60 if interval == "1wk" else 14
        return {sym: _make_candles(sym, end_date, count)}


class _FakeSearchProvider:
    async def search(
        self,
        *,
        query: str,
        max_results: int,
        timeout_seconds: float,
    ) -> list[dict[str, str]]:
        del query, max_results, timeout_seconds
        return [
            {
                "title": f"News {i}",
                "url": f"https://www.reuters.com/markets/news-{i}",
                "snippet": "Quarterly update.",
            }
            for i in range(5)
        ]


class _FakeDecisionTransport:
    def __init__(self, buy_symbols: set[str]) -> None:
        self.buy_symbols = buy_symbols

    async def post_decision(
        self,
        *,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout_seconds: float,
    ) -> dict[str, Any]:
        del url, headers, timeout_seconds
        input_text = str(payload.get("input", ""))
        is_buy = any(f"Symbol: {sym}" in input_text for sym in self.buy_symbols)
        choice = "buy" if is_buy else "hold"
        probs = (
            {"buy": 0.80, "hold": 0.12, "sell": 0.04, "insufficient_data": 0.04}
            if is_buy
            else {"buy": 0.20, "hold": 0.65, "sell": 0.10, "insufficient_data": 0.05}
        )
        return {
            "answers": {
                "has_red_flags": {"type": "noul", "noul": 0.05, "confidence": 0.95},
                "violates_strategy_rules": {"type": "noul", "noul": 0.05, "confidence": 0.95},
                "trend_aligned": {"type": "noul", "noul": 0.85, "confidence": 0.85},
                "news_sentiment": {"type": "score", "score": 3.2, "confidence": 0.8},
                "setup_quality": {"type": "score", "score": 3.4, "confidence": 0.85},
                "risk_reward_clarity": {"type": "score", "score": 2.4, "confidence": 0.8},
                "verdict": {"type": "choice", "choice": choice, "probabilities": probs, "confidence": probs[choice]},
            },
            "usage": {"total_input_tokens": 220, "total_output_tokens": 0, "total_tokens": 220},
        }


class _FakeMarketService:
    def __init__(self) -> None:
        self.tracked: list[str] = []

    async def ensure_tracked_stock(
        self,
        db: AsyncSession,
        symbol: str,
        *,
        lookback_days: int = 30,
    ) -> None:
        del db, lookback_days
        self.tracked.append(symbol)


@pytest.mark.asyncio
async def test_scan_nifty50_stream_requires_auth(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/agents/scan-nifty50/stream?symbols=TCS.NS")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_scan_nifty50_stream_tracks_only_buys_and_handles_errors(
    authenticated_client: AsyncClient,
) -> None:
    fake_market = _FakeMarketProvider(fail_symbol="INFY.NS")
    fake_search = StockNewsWebSearchTool(
        provider=_FakeSearchProvider(),
        trusted_domains=["reuters.com"],
    )
    fake_judge = GeminiDecisionService(
        api_key="test-key",
        transport=_FakeDecisionTransport(buy_symbols={"TCS.NS"}),
    )
    fake_mkt_svc = _FakeMarketService()

    orig_stream = agent_orchestrator.scan_nifty50_stream

    async def _patched_stream(db: AsyncSession, **kwargs: Any) -> Any:
        async for item in orig_stream(
            db,
            market_provider=fake_market,  # type: ignore[arg-type]
            web_search_tool=fake_search,
            decision_service=fake_judge,
            market_service=fake_mkt_svc,  # type: ignore[arg-type]
            ai_paused=False,
            **kwargs,
        ):
            yield item

    with patch.object(agent_orchestrator, "scan_nifty50_stream", side_effect=_patched_stream):
        resp = await authenticated_client.get(
            "/api/v1/agents/scan-nifty50/stream",
            params={"symbols": "TCS.NS,RELIANCE.NS,INFY.NS", "news_limit": 3},
        )

    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]
    events = _parse_sse(resp.text)
    event_names = [name for name, _ in events]

    assert event_names[0] == "scan_started"
    assert event_names[-1] == "scan_completed"
    assert "stock_data_ready" in event_names
    assert "stock_news_ready" in event_names
    assert "stock_decision" in event_names
    assert "stock_error" in event_names

    # Verify news is capped at 3 and 8m / daily_7d are included.
    news_events = [payload for name, payload in events if name == "stock_news_ready"]
    assert all(ev["news_count"] <= 3 for ev in news_events)
    data_events = [payload for name, payload in events if name == "stock_data_ready"]
    assert all("8m" in ev["period_returns"] for ev in data_events)
    assert all(len(ev["daily_7d"]) == 7 for ev in data_events)

    # Verify ONLY BUY stock (TCS.NS) was promoted to daily tracking.
    assert fake_mkt_svc.tracked == ["TCS.NS"]
    summary = events[-1][1]
    assert summary["total"] == 3
    assert summary["buy_count"] == 1
    assert summary["hold_count"] == 1
    assert summary["error_count"] == 1
    assert summary["tracked_symbols"] == ["TCS.NS"]


@pytest.mark.asyncio
async def test_scan_nifty50_stream_respects_ai_paused(db_session: AsyncSession) -> None:
    events = [
        item
        async for item in agent_orchestrator.scan_nifty50_stream(
            db_session,
            symbols=["TCS.NS"],
            ai_paused=True,
        )
    ]
    assert [name for name, _ in events] == ["scan_started", "scan_completed"]
    assert events[-1][1]["processed"] == 0
    assert "AI_PAUSED" in events[-1][1]["message"]


class _BuySellDecisionTransport:
    async def post_decision(
        self,
        *,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout_seconds: float,
    ) -> dict[str, Any]:
        del url, headers, timeout_seconds
        input_text = str(payload.get("input", ""))
        if "Symbol: TCS.NS" in input_text:
            choice = "buy"
            probs = {"buy": 0.80, "hold": 0.12, "sell": 0.04, "insufficient_data": 0.04}
        else:
            choice = "sell"
            probs = {"buy": 0.05, "hold": 0.10, "sell": 0.80, "insufficient_data": 0.05}
        return {
            "answers": {
                "has_red_flags": {"type": "noul", "noul": 0.05, "confidence": 0.95},
                "violates_strategy_rules": {"type": "noul", "noul": 0.05, "confidence": 0.95},
                "trend_aligned": {"type": "noul", "noul": 0.85, "confidence": 0.85},
                "news_sentiment": {"type": "score", "score": 3.2, "confidence": 0.8},
                "setup_quality": {"type": "score", "score": 3.4, "confidence": 0.85},
                "risk_reward_clarity": {"type": "score", "score": 2.4, "confidence": 0.8},
                "verdict": {"type": "choice", "choice": choice, "probabilities": probs, "confidence": probs[choice]},
            },
            "usage": {"total_input_tokens": 200, "total_output_tokens": 0, "total_tokens": 200},
        }


@pytest.mark.asyncio
async def test_scan_nifty50_stream_auto_executes_buy_and_skips_unheld_sell(
    db_session: AsyncSession,
) -> None:
    from app.domains.competitions.models import Competition
    from app.domains.trading.crud import portfolio_crud
    from app.domains.trading.models import PortfolioOwnerType
    from app.domains.trading.service import ensure_competition_portfolios

    comp = Competition(
        name="SSE Auto Trade Test",
        mode="LIVE",
        starting_capital=Decimal("100000.00"),
    )
    db_session.add(comp)
    await db_session.flush()
    await ensure_competition_portfolios(db_session, competition=comp, initial_date=date(2026, 12, 1))
    await db_session.commit()

    fake_market = _FakeMarketProvider()
    fake_search = StockNewsWebSearchTool(
        provider=_FakeSearchProvider(),
        trusted_domains=["reuters.com"],
    )
    fake_judge = GeminiDecisionService(
        api_key="test-key",
        transport=_BuySellDecisionTransport(),
    )
    fake_mkt_svc = _FakeMarketService()

    events = [
        item
        async for item in agent_orchestrator.scan_nifty50_stream(
            db_session,
            symbols=["TCS.NS", "RELIANCE.NS"],
            competition_id=comp.id,
            auto_execute=True,
            trade_date=date(2026, 12, 30),
            market_provider=fake_market,  # type: ignore[arg-type]
            web_search_tool=fake_search,
            decision_service=fake_judge,
            market_service=fake_mkt_svc,  # type: ignore[arg-type]
            ai_paused=False,
        )
    ]

    order_events = [payload for name, payload in events if name == "stock_order"]
    assert len(order_events) == 2

    buy_order = next(o for o in order_events if o["symbol"] == "TCS.NS")
    assert buy_order["side"] == "BUY"
    assert buy_order["status"] == "FILLED"
    assert buy_order["approved_qty"] > 0

    sell_order = next(o for o in order_events if o["symbol"] == "RELIANCE.NS")
    assert sell_order["side"] == "SELL"
    assert sell_order["status"] == "SKIPPED"

    ai_portfolio = await portfolio_crud.get_by_competition_and_owner(
        db_session,
        competition_id=comp.id,
        owner_type=PortfolioOwnerType.AI.value,
    )
    assert ai_portfolio is not None
    assert ai_portfolio.current_cash < Decimal("100000.00")

    summary = events[-1][1]
    assert summary["orders_filled"] == 1
    assert summary["orders_skipped"] == 1
    assert Decimal(summary["ai_cash_remaining"]) == ai_portfolio.current_cash
