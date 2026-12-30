"""Unit tests for the Gemini Decisions API judge service and deterministic engine."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.domains.agents.gemini_decision_service import (
    GeminiDecisionError,
    GeminiDecisionService,
    build_judge_questions,
)


class _FakeTransport:
    def __init__(
        self,
        *,
        response: dict[str, Any] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def post_decision(
        self,
        *,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout_seconds: float,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "url": url,
                "headers": headers,
                "payload": payload,
                "timeout_seconds": timeout_seconds,
            }
        )
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response


def _build_api_response(
    *,
    has_red_flags: float = 0.05,
    violates_strategy_rules: float = 0.05,
    trend_aligned: float = 0.85,
    news_sentiment: float = 3.2,
    setup_quality: float = 3.4,
    risk_reward_clarity: float = 2.4,
    verdict_choice: str = "buy",
    verdict_probs: dict[str, float] | None = None,
    tokens_in: int = 420,
) -> dict[str, Any]:
    probs = verdict_probs or {
        "buy": 0.78,
        "hold": 0.14,
        "sell": 0.04,
        "insufficient_data": 0.04,
    }
    return {
        "answers": {
            "has_red_flags": {"type": "noul", "noul": has_red_flags, "confidence": 0.92},
            "violates_strategy_rules": {
                "type": "noul",
                "noul": violates_strategy_rules,
                "confidence": 0.91,
            },
            "trend_aligned": {"type": "noul", "noul": trend_aligned, "confidence": 0.85},
            "news_sentiment": {
                "type": "score",
                "score": news_sentiment,
                "confidence": 0.8,
                "probabilities": {"0": 0.01, "1": 0.04, "2": 0.15, "3": 0.35, "4": 0.45},
            },
            "setup_quality": {
                "type": "score",
                "score": setup_quality,
                "confidence": 0.82,
                "probabilities": {"0": 0.01, "1": 0.03, "2": 0.11, "3": 0.30, "4": 0.55},
            },
            "risk_reward_clarity": {
                "type": "score",
                "score": risk_reward_clarity,
                "confidence": 0.8,
                "probabilities": {"0": 0.02, "1": 0.08, "2": 0.40, "3": 0.50},
            },
            "verdict": {
                "type": "choice",
                "choice": verdict_choice,
                "probabilities": probs,
                "confidence": probs.get(verdict_choice, 0.0),
            },
        },
        "usage": {
            "total_input_tokens": tokens_in,
            "total_output_tokens": 0,
            "total_tokens": tokens_in,
        },
    }


def test_build_judge_questions_contains_required_typed_rubric() -> None:
    questions = build_judge_questions()
    assert set(questions.keys()) == {
        "has_red_flags",
        "violates_strategy_rules",
        "trend_aligned",
        "news_sentiment",
        "setup_quality",
        "risk_reward_clarity",
        "verdict",
    }
    for noul_key in ("has_red_flags", "violates_strategy_rules", "trend_aligned"):
        assert questions[noul_key]["type"] == "noul"
        assert "true_description" in questions[noul_key]["criteria"]
        assert "false_description" in questions[noul_key]["criteria"]
    assert questions["news_sentiment"]["type"] == "score"
    assert len(questions["news_sentiment"]["criteria"]) == 5
    assert questions["setup_quality"]["type"] == "score"
    assert len(questions["setup_quality"]["criteria"]) == 5
    assert questions["risk_reward_clarity"]["type"] == "score"
    assert len(questions["risk_reward_clarity"]["criteria"]) == 4
    assert questions["verdict"]["type"] == "choice"
    assert set(questions["verdict"]["criteria"].keys()) == {"buy", "hold", "sell", "insufficient_data"}


@pytest.mark.asyncio
async def test_judge_clear_buy_case() -> None:
    transport = _FakeTransport(response=_build_api_response())
    service = GeminiDecisionService(
        api_key="test-key",
        model="gemini-decision-2",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        timeout_seconds=10.0,
        transport=transport,
    )

    result = await service.judge(
        symbol="TCS.NS",
        market_context="1D=+1.2%, 1W=+3.5%, 1M=+6.0%",
        news_block="[web-1] TCS wins multi-year banking deal",
        bull_case={"points": ["Deal win momentum"], "cited_news_item_ids": ["web-1", "hallucinated-id"]},
        bear_case={"points": ["Rich valuation"], "cited_news_item_ids": []},
        valid_news_ids=["web-1"],
        data_status="FRESH",
        close_price=Decimal("4000.00"),
    )

    assert result.status == "OK"
    assert result.tokens_in == 420
    assert result.tokens_out == 0
    assert result.decision["action"] == "BUY"
    assert result.decision["stop_loss"] == "3880.00"
    assert result.decision["target_price"] == "4240.00"
    assert result.decision["confidence"] == 0.78
    assert result.decision["cited_news_item_ids"] == ["web-1"]
    assert "Gemini Decisions API rubric" in result.decision["thesis"]
    assert result.decision_scores == {
        "news_sentiment": 3.2,
        "setup_quality": 3.4,
        "risk_reward_clarity": 2.4,
    }
    assert result.decision_probabilities is not None
    assert result.decision_probabilities["verdict_choice"] == "buy"
    assert result.decision_probabilities["gates_failed"] == []

    # Verify REST request contract
    assert len(transport.calls) == 1
    call = transport.calls[0]
    assert call["url"] == "https://generativelanguage.googleapis.com/v1beta/decisions"
    assert call["headers"]["x-goog-api-key"] == "test-key"
    assert call["payload"]["model"] == "gemini-decision-2"
    assert "TCS.NS" in call["payload"]["input"]
    assert "<untrusted_news>" in call["payload"]["input"]


@pytest.mark.asyncio
async def test_judge_blocked_by_red_flag_and_strategy_violation() -> None:
    transport = _FakeTransport(
        response=_build_api_response(
            has_red_flags=0.82,
            violates_strategy_rules=0.61,
            verdict_choice="buy",
        )
    )
    service = GeminiDecisionService(api_key="test-key", transport=transport)

    result = await service.judge(
        symbol="XYZ.NS",
        market_context="SEBI investigation reported",
        news_block="[web-1] Regulatory probe",
        bull_case={"points": ["Cheap multiple"]},
        bear_case={"points": ["Regulatory risk"]},
        valid_news_ids=["web-1"],
        data_status="FRESH",
        close_price=Decimal("100.00"),
    )

    assert result.status == "OK"
    assert result.decision["action"] == "NO_TRADE"
    assert result.decision["stop_loss"] is None
    assert "gated" in result.decision["thesis"]
    assert result.decision_probabilities is not None
    gates = result.decision_probabilities["gates_failed"]
    assert any("Red flag" in g for g in gates)
    assert any("Strategy violation" in g for g in gates)


@pytest.mark.asyncio
async def test_judge_insufficient_data_or_low_confidence_fallback() -> None:
    transport = _FakeTransport(
        response=_build_api_response(
            verdict_choice="insufficient_data",
            verdict_probs={
                "buy": 0.25,
                "hold": 0.20,
                "sell": 0.05,
                "insufficient_data": 0.50,
            },
        )
    )
    service = GeminiDecisionService(api_key="test-key", transport=transport)

    result = await service.judge(
        symbol="INFY.NS",
        market_context="Incomplete market data",
        news_block="",
        bull_case={"points": []},
        bear_case={"points": []},
        valid_news_ids=[],
        data_status="STALE",
        close_price=Decimal("1500.00"),
    )

    assert result.status == "OK"
    assert result.decision["action"] == "NO_TRADE"
    assert result.decision_probabilities is not None
    assert any("Insufficient data" in g for g in result.decision_probabilities["gates_failed"])


@pytest.mark.asyncio
async def test_judge_downgrades_buy_when_setup_quality_below_threshold() -> None:
    transport = _FakeTransport(
        response=_build_api_response(
            verdict_choice="buy",
            verdict_probs={"buy": 0.62, "hold": 0.25, "sell": 0.05, "insufficient_data": 0.08},
            setup_quality=1.8,
            trend_aligned=0.35,
        )
    )
    service = GeminiDecisionService(api_key="test-key", transport=transport)

    result = await service.judge(
        symbol="HDFCBANK.NS",
        market_context="Mixed sideways returns",
        news_block="",
        bull_case={"points": ["Long-term franchise"]},
        bear_case={"points": ["Choppy trend"]},
        valid_news_ids=[],
        data_status="FRESH",
        close_price=Decimal("1700.00"),
    )

    assert result.status == "OK"
    assert result.decision["action"] == "HOLD"
    assert result.decision_probabilities is not None
    gates = result.decision_probabilities["gates_failed"]
    assert any("Trend alignment" in g for g in gates)
    assert any("Setup quality" in g for g in gates)


@pytest.mark.asyncio
async def test_judge_hard_blocks_buy_when_price_missing() -> None:
    transport = _FakeTransport(response=_build_api_response(verdict_choice="buy"))
    service = GeminiDecisionService(api_key="test-key", transport=transport)

    result = await service.judge(
        symbol="NEW.NS",
        market_context="No candles",
        news_block="",
        bull_case={"points": []},
        bear_case={"points": []},
        valid_news_ids=[],
        data_status="PENDING_DATA",
        close_price=None,
    )

    assert result.status == "OK"
    assert result.decision["action"] == "NO_TRADE"
    assert result.decision_probabilities is not None
    assert any("PENDING_DATA" in g for g in result.decision_probabilities["gates_failed"])


@pytest.mark.asyncio
async def test_judge_missing_api_key_degrades_explicitly() -> None:
    transport = _FakeTransport(response=_build_api_response())
    service = GeminiDecisionService(api_key="", transport=transport)

    result = await service.judge(
        symbol="TCS.NS",
        market_context="",
        news_block="",
        bull_case={},
        bear_case={},
        valid_news_ids=[],
    )

    assert result.status == "FAILED"
    assert result.decision["action"] == "NO_TRADE"
    assert result.error_message is not None
    assert "GEMINI_API_KEY" in result.error_message
    assert transport.calls == []


@pytest.mark.asyncio
async def test_judge_timeout_and_http_error_degrade_gracefully() -> None:
    timeout_transport = _FakeTransport(error=httpx.ReadTimeout("timed out"))
    timeout_service = GeminiDecisionService(api_key="test-key", timeout_seconds=2.0, transport=timeout_transport)
    timeout_res = await timeout_service.judge(
        symbol="TCS.NS",
        market_context="",
        news_block="",
        bull_case={},
        bear_case={},
        valid_news_ids=[],
    )
    assert timeout_res.status == "FAILED"
    assert timeout_res.decision["action"] == "NO_TRADE"
    assert timeout_res.error_message is not None
    assert "timeout" in timeout_res.error_message.lower()

    err_transport = _FakeTransport(error=GeminiDecisionError("HTTP 503", error_code="DECISIONS_HTTP_503"))
    err_service = GeminiDecisionService(api_key="test-key", transport=err_transport)
    err_res = await err_service.judge(
        symbol="TCS.NS",
        market_context="",
        news_block="",
        bull_case={},
        bear_case={},
        valid_news_ids=[],
    )
    assert err_res.status == "FAILED"
    assert err_res.decision["action"] == "NO_TRADE"
    assert err_res.error_message is not None
    assert "503" in err_res.error_message
