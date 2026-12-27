"""Unit tests for LLMRouter: failover, repair retry, cache, budgets, and AI_PAUSED."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from app.domains.agents.llm_router import LLMRouter, RawLLMResult, RunBudget
from app.domains.agents.schemas import CaseArgument

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class FakeProvider:
    """In-memory fake provider returning scripted responses or raising errors."""

    def __init__(self, name: str, model: str, responses: list[RawLLMResult | Exception]) -> None:
        self.name = name
        self.model = model
        self._responses = list(responses)
        self.calls = 0

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> RawLLMResult:
        self.calls += 1
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.mark.asyncio
async def test_gemini_429_triggers_failover_to_groq() -> None:
    gemini = FakeProvider("gemini", "gemini-2.5-flash", [RuntimeError("HTTP 429 rate limit")])
    groq = FakeProvider(
        "groq",
        "llama-3.3-70b-versatile",
        [
            RawLLMResult(
                text=json.dumps({"points": ["Strong volume breakout"], "cited_news_item_ids": []}),
                tokens_in=50,
                tokens_out=20,
            )
        ],
    )
    router = LLMRouter(providers=[gemini, groq])
    budget = RunBudget(max_calls=10, max_tokens=5000)

    res = await router.invoke_structured(
        schema=CaseArgument,
        prompt_version="bull-v1",
        system_prompt="Analyze upside",
        user_prompt="TCS.NS",
        budget=budget,
        ai_paused=False,
    )

    assert res.status == "OK"
    assert res.provider == "groq"
    assert gemini.calls == 1
    assert groq.calls == 1
    assert res.parsed == {"points": ["Strong volume breakout"], "cited_news_item_ids": []}
    assert any("gemini" in w for w in budget.warnings)


@pytest.mark.asyncio
async def test_malformed_json_gets_one_repair_retry_then_succeeds() -> None:
    provider = FakeProvider(
        "gemini",
        "gemini-2.5-flash",
        [
            RawLLMResult(text="{not valid json", tokens_in=30, tokens_out=10),
            RawLLMResult(
                text=json.dumps({"points": ["Recovered after repair"], "cited_news_item_ids": []}),
                tokens_in=40,
                tokens_out=15,
            ),
        ],
    )
    router = LLMRouter(providers=[provider])
    budget = RunBudget(max_calls=5, max_tokens=5000)

    res = await router.invoke_structured(
        schema=CaseArgument,
        prompt_version="bull-v1",
        system_prompt="Analyze upside",
        user_prompt="INFY.NS",
        budget=budget,
        ai_paused=False,
    )

    assert res.status == "OK"
    assert provider.calls == 2
    assert res.parsed == {"points": ["Recovered after repair"], "cited_news_item_ids": []}


@pytest.mark.asyncio
async def test_malformed_json_exhausts_retry_and_degrades() -> None:
    provider = FakeProvider(
        "gemini",
        "gemini-2.5-flash",
        [
            RawLLMResult(text="broken-1", tokens_in=10, tokens_out=5),
            RawLLMResult(text="broken-2", tokens_in=10, tokens_out=5),
        ],
    )
    router = LLMRouter(providers=[provider])
    budget = RunBudget(max_calls=10, max_tokens=5000)

    res = await router.invoke_structured(
        schema=CaseArgument,
        prompt_version="bear-v1",
        system_prompt="Analyze downside",
        user_prompt="INFY.NS",
        budget=budget,
        ai_paused=False,
    )

    assert res.status == "SCHEMA_ERROR"
    assert res.parsed is None
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_ai_paused_skips_all_providers() -> None:
    provider = FakeProvider("gemini", "gemini-2.5-flash", [])
    router = LLMRouter(providers=[provider])
    budget = RunBudget(max_calls=10, max_tokens=5000)

    res = await router.invoke_structured(
        schema=CaseArgument,
        prompt_version="bull-v1",
        system_prompt="sys",
        user_prompt="usr",
        budget=budget,
        ai_paused=True,
    )

    assert res.status == "PAUSED"
    assert res.parsed is None
    assert provider.calls == 0


@pytest.mark.asyncio
async def test_cache_hit_skips_provider_on_second_call(db_session: AsyncSession) -> None:
    provider = FakeProvider(
        "gemini",
        "gemini-2.5-flash",
        [
            RawLLMResult(
                text=json.dumps({"points": ["Cached point"], "cited_news_item_ids": []}), tokens_in=42, tokens_out=18
            )
        ],
    )
    router = LLMRouter(providers=[provider])
    budget = RunBudget(max_calls=10, max_tokens=5000)

    first = await router.invoke_structured(
        schema=CaseArgument,
        prompt_version="bull-v1",
        system_prompt="sys",
        user_prompt="RELIANCE.NS",
        budget=budget,
        db=db_session,
        use_cache=True,
        ai_paused=False,
    )
    assert first.status == "OK"
    assert first.cache_hit is False
    assert provider.calls == 1

    second = await router.invoke_structured(
        schema=CaseArgument,
        prompt_version="bull-v1",
        system_prompt="sys",
        user_prompt="RELIANCE.NS",
        budget=budget,
        db=db_session,
        use_cache=True,
        ai_paused=False,
    )
    assert second.status == "CACHE_HIT"
    assert second.cache_hit is True
    assert second.parsed == first.parsed
    assert provider.calls == 1
    assert budget.cache_hits == 1
