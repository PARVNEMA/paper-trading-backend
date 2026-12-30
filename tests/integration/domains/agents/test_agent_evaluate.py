"""Integration tests for stateless single-symbol ``POST /api/v1/agents/evaluate``."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.domains.agents.gemini_decision_service import GeminiDecisionService
from app.domains.agents.llm_router import LLMRouter, RawLLMResult
from app.domains.agents.models import AgentRun, ValidationStatus
from app.domains.agents.schemas import AgentEvaluateResponse, AgentNewsTestResponse
from app.domains.agents.service import agent_orchestrator
from app.domains.agents.tools.web_search import StockNewsWebSearchTool, compute_result_id
from app.domains.market_data.indicators import compute_period_returns, format_period_returns
from app.domains.market_data.models import DataStatus, MarketCandle, Stock
from app.domains.market_data.providers.base import CandleData

if TYPE_CHECKING:
    from httpx import AsyncClient
    from sqlalchemy.ext.asyncio import AsyncSession


class _FakeSearchProvider:
    def __init__(self, url: str) -> None:
        self.url = url

    async def search(
        self,
        *,
        query: str,
        max_results: int,
        timeout_seconds: float,
    ) -> list[dict[str, str]]:
        return [
            {
                "title": "TCS wins banking deal",
                "url": self.url,
                "snippet": "Multi-year deal announced.",
            }
        ]


class _FakeDebateProvider:
    def __init__(self, *, news_id: str) -> None:
        self.name = "gemini"
        self.model = "gemini-2.5-flash"
        self._news_id = news_id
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
            payload = {
                "symbol": "TCS.NS",
                "action": "BUY",
                "thesis": "Strong momentum and deal win.",
                "bull_arguments": ["Positive catalyst"],
                "bear_arguments": ["Valuation risk"],
                "invalidating_conditions": ["Close below 3900"],
                "cited_news_item_ids": [self._news_id],
                "entry_rule": "NEXT_SESSION_OPEN",
                "stop_loss": "3900.00",
                "target_price": "4300.00",
                "confidence": 0.78,
                "uncertainties": [],
            }
        else:
            payload = {"points": ["Evidence-backed thesis."], "cited_news_item_ids": [self._news_id]}
        return RawLLMResult(
            text=json.dumps(payload),
            tokens_in=80,
            tokens_out=40,
        )


class _FakeDecisionsTransport:
    async def post_decision(
        self,
        *,
        url: str,
        headers: dict[str, str],
        payload: dict[str, object],
        timeout_seconds: float,
    ) -> dict[str, object]:
        del url, headers, payload, timeout_seconds
        return {
            "answers": {
                "has_red_flags": {"type": "noul", "noul": 0.05, "confidence": 0.95},
                "violates_strategy_rules": {"type": "noul", "noul": 0.05, "confidence": 0.95},
                "trend_aligned": {"type": "noul", "noul": 0.85, "confidence": 0.85},
                "news_sentiment": {"type": "score", "score": 3.3, "confidence": 0.8},
                "setup_quality": {"type": "score", "score": 3.5, "confidence": 0.85},
                "risk_reward_clarity": {"type": "score", "score": 2.4, "confidence": 0.8},
                "verdict": {
                    "type": "choice",
                    "choice": "buy",
                    "probabilities": {"buy": 0.78, "hold": 0.14, "sell": 0.04, "insufficient_data": 0.04},
                    "confidence": 0.78,
                },
            },
            "usage": {"total_input_tokens": 300, "total_output_tokens": 0, "total_tokens": 300},
        }


class _FakeMarketProvider:
    def __init__(
        self,
        *,
        weekly_candles: list[CandleData] | None = None,
        daily_candles: list[CandleData] | None = None,
    ) -> None:
        self.weekly_candles = weekly_candles or []
        self.daily_candles = daily_candles or []
        self.calls: list[tuple[str, date, date]] = []

    async def get_history(
        self,
        symbols: list[str],
        start: date,
        end: date,
        *,
        interval: str = "1d",
    ) -> dict[str, list[CandleData]]:
        self.calls.append((interval, start, end))
        sym = symbols[0]
        if interval == "1wk":
            return {sym: list(self.weekly_candles)}
        return {sym: list(self.daily_candles)}


def _make_candle(symbol: str, candle_date: date, close: str, *, interval: str = "1d") -> CandleData:
    price = Decimal(close)
    return CandleData(
        symbol=symbol,
        candle_date=candle_date,
        open_price=price,
        high_price=price + Decimal("5.00"),
        low_price=price - Decimal("5.00"),
        close_price=price,
        adj_close=price,
        volume=100_000,
        interval=interval,
    )


def test_compute_and_format_period_returns() -> None:
    latest = date(2026, 12, 29)
    daily = [
        _make_candle("TCS.NS", latest - timedelta(days=3), "2490.00"),
        _make_candle("TCS.NS", latest - timedelta(days=1), "2480.00"),
        _make_candle("TCS.NS", latest, "2500.00"),
    ]
    weekly = [
        _make_candle("TCS.NS", latest - timedelta(days=370), "2000.00", interval="1wk"),
        _make_candle("TCS.NS", latest - timedelta(days=185), "2200.00", interval="1wk"),
        _make_candle("TCS.NS", latest - timedelta(days=95), "2400.00", interval="1wk"),
        _make_candle("TCS.NS", latest - timedelta(days=32), "2600.00", interval="1wk"),
        _make_candle("TCS.NS", latest - timedelta(days=8), "2450.00", interval="1wk"),
    ]
    as_of_date, close_price, returns = compute_period_returns(daily_candles=daily, weekly_candles=weekly)

    assert as_of_date == latest
    assert close_price == Decimal("2500.0000")
    assert returns["1d"] is not None and returns["1d"].change == Decimal("20.00")
    assert returns["1w"] is not None and returns["1w"].change == Decimal("50.00")
    assert returns["1m"] is not None and returns["1m"].change == Decimal("-100.00")
    assert returns["3m"] is not None and returns["3m"].change == Decimal("100.00")
    assert returns["6m"] is not None and returns["6m"].change == Decimal("300.00")
    assert returns["12m"] is not None and returns["12m"].change == Decimal("500.00")

    formatted = format_period_returns(returns)
    assert "1D=+20.00 (+0.81%)" in formatted
    assert "1M=-100.00 (-3.85%)" in formatted
    assert "12M=+500.00 (+25.00%)" in formatted


def test_compute_period_returns_short_history_returns_none_for_missing_horizons() -> None:
    latest = date(2026, 12, 29)
    daily = [
        _make_candle("NEW.NS", latest - timedelta(days=1), "100.00"),
        _make_candle("NEW.NS", latest, "105.00"),
    ]
    weekly = [_make_candle("NEW.NS", latest - timedelta(days=10), "95.00", interval="1wk")]
    _, _, returns = compute_period_returns(daily_candles=daily, weekly_candles=weekly)

    assert returns["1d"] is not None and returns["1d"].change == Decimal("5.00")
    assert returns["1w"] is not None and returns["1w"].change == Decimal("10.00")
    assert returns["1m"] is None
    assert returns["3m"] is None
    assert returns["6m"] is None
    assert returns["12m"] is None
    assert "12M=n/a" in format_period_returns(returns)


@pytest.mark.asyncio
async def test_evaluate_symbol_with_live_1wk_and_7d_is_stateless(db_session: AsyncSession) -> None:
    today = datetime.now(UTC).date()
    weekly = [
        _make_candle("TCS.NS", today - timedelta(days=370), "2000.00", interval="1wk"),
        _make_candle("TCS.NS", today - timedelta(days=185), "2200.00", interval="1wk"),
        _make_candle("TCS.NS", today - timedelta(days=95), "2350.00", interval="1wk"),
        _make_candle("TCS.NS", today - timedelta(days=35), "2400.00", interval="1wk"),
        _make_candle("TCS.NS", today - timedelta(days=8), "2450.00", interval="1wk"),
    ]
    daily = [
        _make_candle("TCS.NS", today - timedelta(days=1), "2480.00"),
        _make_candle("TCS.NS", today, "2500.00"),
    ]
    market_provider = _FakeMarketProvider(weekly_candles=weekly, daily_candles=daily)

    url = "https://economictimes.indiatimes.com/tcs-deal"
    news_id = compute_result_id(url)
    fake_provider = _FakeDebateProvider(news_id=news_id)

    res = await agent_orchestrator.evaluate_symbol(
        db_session,
        symbol="tcs.ns",
        trade_date=today,
        fetch_news=True,
        use_cache=False,
        llm_router=LLMRouter(providers=[fake_provider]),
        decision_service=GeminiDecisionService(api_key="test-key", transport=_FakeDecisionsTransport()),
        web_search_tool=StockNewsWebSearchTool(provider=_FakeSearchProvider(url=url)),
        market_provider=market_provider,  # type: ignore[arg-type]
        ai_paused=False,
    )

    assert res.symbol == "TCS.NS"
    assert res.data_status == DataStatus.FRESH.value
    assert res.close_price == Decimal("2500.0000")
    assert set(res.period_returns.keys()) == {"1d", "1w", "1m", "3m", "6m", "12m"}
    assert res.period_returns["1d"] is not None
    assert res.period_returns["12m"] is not None
    assert "1D=" in res.period_returns_summary
    assert res.indicators is None
    assert {interval for interval, _, _ in market_provider.calls} == {"1wk", "1d"}
    assert res.news_count == 1
    assert res.validation_status == ValidationStatus.VALID.value
    assert res.decision["action"] == "BUY"
    assert res.decision_scores is not None
    assert res.decision_scores["setup_quality"] == 3.5
    assert res.decision_probabilities is not None
    assert res.decision_probabilities["verdict_choice"] == "buy"
    assert len(res.call_logs) == 3
    assert res.llm_calls_count == 3
    assert fake_provider.calls == 2

    # Confirm zero Stock, MarketCandle, or AgentRun rows were persisted.
    assert (await db_session.execute(select(AgentRun))).scalars().all() == []
    assert (await db_session.execute(select(Stock))).scalars().all() == []
    assert (await db_session.execute(select(MarketCandle))).scalars().all() == []


@pytest.mark.asyncio
async def test_evaluate_symbol_without_candles_warns_and_still_runs(db_session: AsyncSession) -> None:
    url = "https://economictimes.indiatimes.com/infy-update"
    news_id = compute_result_id(url)
    fake_provider = _FakeDebateProvider(news_id=news_id)
    empty_market = _FakeMarketProvider()

    res = await agent_orchestrator.evaluate_symbol(
        db_session,
        symbol="INFY.NS",
        trade_date=date(2026, 12, 29),
        fetch_news=True,
        use_cache=False,
        llm_router=LLMRouter(providers=[fake_provider]),
        decision_service=GeminiDecisionService(api_key="test-key", transport=_FakeDecisionsTransport()),
        web_search_tool=StockNewsWebSearchTool(provider=_FakeSearchProvider(url=url)),
        market_provider=empty_market,  # type: ignore[arg-type]
        ai_paused=False,
    )

    assert res.symbol == "INFY.NS"
    assert res.data_status == DataStatus.PENDING_DATA.value
    assert res.close_price is None
    assert res.period_returns == {}
    assert any("no live price candles" in w for w in res.warnings)
    assert res.decision["action"] == "NO_TRADE"
    assert res.llm_calls_count == 3


@pytest.mark.asyncio
async def test_evaluate_symbol_respects_ai_paused(db_session: AsyncSession) -> None:
    fake_provider = _FakeDebateProvider(news_id="web-1")
    empty_market = _FakeMarketProvider()
    res = await agent_orchestrator.evaluate_symbol(
        db_session,
        symbol="RELIANCE.NS",
        fetch_news=False,
        llm_router=LLMRouter(providers=[fake_provider]),
        market_provider=empty_market,  # type: ignore[arg-type]
        ai_paused=True,
    )

    assert res.validation_status == ValidationStatus.NO_TRADE.value
    assert any("AI_PAUSED" in e for e in res.errors)
    assert fake_provider.calls == 0


@pytest.mark.asyncio
async def test_evaluate_route_requires_auth(client: AsyncClient) -> None:
    resp = await client.post("/api/v1/agents/evaluate", json={"symbol": "TCS.NS"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_evaluate_route_returns_envelope(
    authenticated_client: AsyncClient,
) -> None:
    mock_result = AgentEvaluateResponse(
        symbol="TCS.NS",
        trade_date=date(2026, 12, 29),
        data_status=DataStatus.PENDING_DATA.value,
        decision={"symbol": "TCS.NS", "action": "NO_TRADE", "confidence": 0.0, "thesis": "Test"},
        validation_status=ValidationStatus.NO_TRADE.value,
        warnings=["TCS.NS: no valid candles in DB as of 2026-12-29"],
    )
    with patch.object(agent_orchestrator, "evaluate_symbol", new=AsyncMock(return_value=mock_result)):
        resp = await authenticated_client.post(
            "/api/v1/agents/evaluate",
            json={"symbol": "TCS.NS", "fetch_news": False},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["symbol"] == "TCS.NS"
    assert body["data"]["decision"]["action"] == "NO_TRADE"


@pytest.mark.asyncio
async def test_news_search_diagnostics_reports_raw_and_filtered() -> None:
    class _MixedSearchProvider:
        async def search(
            self,
            *,
            query: str,
            max_results: int,
            timeout_seconds: float,
        ) -> list[dict[str, str]]:
            return [
                {
                    "title": "TCS order win",
                    "url": "https://economictimes.indiatimes.com/tcs-order",
                    "snippet": "Trusted article.",
                },
                {
                    "title": "Untrusted rumor",
                    "url": "https://random-blog.example.com/tcs",
                    "snippet": "Should be filtered.",
                },
            ]

    tool = StockNewsWebSearchTool(provider=_MixedSearchProvider())
    res = await agent_orchestrator.test_news_search(symbol="tcs.ns", web_search_tool=tool)

    assert res.symbol == "TCS.NS"
    assert res.raw_count == 2
    assert res.filtered_out_count == 1
    assert res.accepted_count == 1
    assert res.filtered_out_sample[0]["domain"] == "random-blog.example.com"
    assert res.error is None


@pytest.mark.asyncio
async def test_news_test_route_requires_auth(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/agents/news-test?symbol=TCS.NS")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_news_test_route_returns_envelope(authenticated_client: AsyncClient) -> None:
    mock_result = AgentNewsTestResponse(
        symbol="TCS.NS",
        query="TCS NSE stock news",
        scoped_query="TCS NSE stock news (site:economictimes.indiatimes.com)",
        enabled=True,
        trusted_domains=["economictimes.indiatimes.com"],
        raw_count=1,
        accepted_count=1,
        articles=[{"id": "web-abc", "title": "TCS news"}],
    )
    with patch.object(agent_orchestrator, "test_news_search", new=AsyncMock(return_value=mock_result)):
        resp = await authenticated_client.get("/api/v1/agents/news-test?symbol=TCS.NS")

    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["symbol"] == "TCS.NS"
    assert body["data"]["accepted_count"] == 1


@pytest.mark.asyncio
async def test_google_news_rss_parsing_and_source_domain_filter() -> None:
    from app.domains.agents.tools.web_search import parse_google_news_rss

    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Eternal shares gain on order book update - Economic Times</title>
        <link>https://news.google.com/rss/articles/abc123</link>
        <description>Shares rose in early trade.</description>
        <source url="https://economictimes.indiatimes.com">Economic Times</source>
      </item>
      <item>
        <title>Random blog post</title>
        <link>https://news.google.com/rss/articles/xyz999</link>
        <description>Untrusted source.</description>
        <source url="https://untrusted-site.example.com">Untrusted</source>
      </item>
    </channel></rss>
    """
    parsed = parse_google_news_rss(rss_xml, max_results=5)
    assert len(parsed) == 2

    class _FakeRSSProvider:
        async def search(self, *, query: str, max_results: int, timeout_seconds: float) -> list[dict[str, str]]:
            assert query == "ETERNAL NSE stock news"
            return parsed

    tool = StockNewsWebSearchTool(provider=_FakeRSSProvider())
    diag = await tool.search_for_symbol_with_diagnostics("ETERNAL.NS", company_name="eternal")
    assert diag.raw_count == 2
    assert diag.filtered_out_count == 1
    assert diag.accepted_count == 1
    assert diag.results[0].domain == "economictimes.indiatimes.com"
    assert diag.results[0].source_name == "Economic Times"
