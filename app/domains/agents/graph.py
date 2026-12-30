"""LangGraph Bull-vs-Bear debate workflow.

Topology:
    START -> bull  \\
                     -> judge -> validate_citations -> END
    START -> bear  /

All nodes are pure async functions returning partial state updates.
No ``fastapi`` imports.
"""

from __future__ import annotations

import json
import operator
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.domains.agents.nodes.prompts import (
    BEAR_PROMPT_VERSION,
    BEAR_SYSTEM_PROMPT,
    BULL_PROMPT_VERSION,
    BULL_SYSTEM_PROMPT,
    JUDGE_PROMPT_VERSION,
    JUDGE_SYSTEM_PROMPT,
)
from app.domains.agents.nodes.validators import validate_citations_and_decision
from app.domains.agents.schemas import AgentDecisionOutput, CaseArgument

if TYPE_CHECKING:
    from langgraph.graph.state import CompiledStateGraph
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.domains.agents.gemini_decision_service import GeminiDecisionService
    from app.domains.agents.llm_router import LLMCallResult, LLMRouter, RunBudget


class DebateState(TypedDict, total=False):
    """Serializable LangGraph state for a single symbol debate."""

    run_id: str
    snapshot_id: str
    symbol: str
    data_status: str
    close_price: str | None
    market_context: str
    news_block: str
    valid_news_ids: list[str]
    bull_case: dict[str, Any]
    bear_case: dict[str, Any]
    decision: dict[str, Any]
    decision_scores: dict[str, float] | None
    decision_probabilities: dict[str, Any] | None
    validation_status: str
    errors: Annotated[list[str], operator.add]
    call_logs: Annotated[list[dict[str, Any]], operator.add]


def _serialize_call_log(symbol: str, node_name: str, res: LLMCallResult) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "node_name": node_name,
        "provider": res.provider,
        "model": res.model,
        "prompt_version": res.prompt_version,
        "prompt_hash": res.prompt_hash,
        "cache_hit": res.cache_hit,
        "tokens_in": res.tokens_in,
        "tokens_out": res.tokens_out,
        "latency_ms": res.latency_ms,
        "status": res.status,
        "error_message": res.error_message,
    }


def _fallback_decision(symbol: str, reason: str) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "action": "NO_TRADE",
        "thesis": reason,
        "bull_arguments": [],
        "bear_arguments": [],
        "invalidating_conditions": [],
        "cited_news_item_ids": [],
        "entry_rule": "NEXT_SESSION_OPEN",
        "stop_loss": None,
        "target_price": None,
        "confidence": 0.0,
        "uncertainties": [reason],
    }


def build_debate_graph(
    *,
    llm_router: LLMRouter,
    budget: RunBudget,
    db: AsyncSession | None = None,
    use_cache: bool = True,
    ai_paused: bool | None = None,
    decision_service: GeminiDecisionService | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Compile the Bull-vs-Bear -> Judge -> Citation Validator LangGraph workflow."""

    async def bull_node(state: DebateState) -> dict[str, Any]:
        symbol = state["symbol"]
        user_prompt = (
            f"Symbol: {symbol}\n"
            f"Market context: {state.get('market_context', '')}\n"
            f"<untrusted_news>\n{state.get('news_block', '')}\n</untrusted_news>"
        )
        res = await llm_router.invoke_structured(
            schema=CaseArgument,
            prompt_version=BULL_PROMPT_VERSION,
            system_prompt=BULL_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            budget=budget,
            db=db,
            use_cache=use_cache,
            ai_paused=ai_paused,
        )
        log = _serialize_call_log(symbol, "bull", res)
        if res.parsed is None:
            return {
                "bull_case": {"points": ["Unavailable"], "cited_news_item_ids": []},
                "call_logs": [log],
                "errors": [res.error_message or "Bull node failed"],
            }
        return {"bull_case": res.parsed, "call_logs": [log]}

    async def bear_node(state: DebateState) -> dict[str, Any]:
        symbol = state["symbol"]
        user_prompt = (
            f"Symbol: {symbol}\n"
            f"Market context: {state.get('market_context', '')}\n"
            f"<untrusted_news>\n{state.get('news_block', '')}\n</untrusted_news>"
        )
        res = await llm_router.invoke_structured(
            schema=CaseArgument,
            prompt_version=BEAR_PROMPT_VERSION,
            system_prompt=BEAR_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            budget=budget,
            db=db,
            use_cache=use_cache,
            ai_paused=ai_paused,
        )
        log = _serialize_call_log(symbol, "bear", res)
        if res.parsed is None:
            return {
                "bear_case": {"points": ["Unavailable"], "cited_news_item_ids": []},
                "call_logs": [log],
                "errors": [res.error_message or "Bear node failed"],
            }
        return {"bear_case": res.parsed, "call_logs": [log]}

    async def judge_node(state: DebateState) -> dict[str, Any]:
        symbol = state["symbol"]
        if decision_service is not None:
            raw_close = state.get("close_price")
            close_dec = Decimal(raw_close) if raw_close is not None else None
            judge_res = await decision_service.judge(
                symbol=symbol,
                market_context=state.get("market_context", ""),
                news_block=state.get("news_block", ""),
                bull_case=state.get("bull_case", {}),
                bear_case=state.get("bear_case", {}),
                valid_news_ids=state.get("valid_news_ids", []),
                data_status=state.get("data_status", "UNKNOWN"),
                close_price=close_dec,
            )
            budget.calls_used += 1
            budget.tokens_in += judge_res.tokens_in
            budget.tokens_out += judge_res.tokens_out
            log = {
                "symbol": symbol,
                "node_name": "judge",
                "provider": judge_res.provider,
                "model": judge_res.model,
                "prompt_version": judge_res.prompt_version,
                "prompt_hash": f"{judge_res.prompt_version}:{symbol}",
                "cache_hit": False,
                "tokens_in": judge_res.tokens_in,
                "tokens_out": judge_res.tokens_out,
                "latency_ms": judge_res.latency_ms,
                "status": judge_res.status,
                "error_message": judge_res.error_message,
            }
            update: dict[str, Any] = {
                "decision": judge_res.decision,
                "decision_scores": judge_res.decision_scores,
                "decision_probabilities": judge_res.decision_probabilities,
                "call_logs": [log],
            }
            if judge_res.error_message:
                update["errors"] = [judge_res.error_message]
            return update

        user_prompt = (
            f"Symbol: {symbol}\n"
            f"Market context: {state.get('market_context', '')}\n"
            f"Bull case: {json.dumps(state.get('bull_case', {}))}\n"
            f"Bear case: {json.dumps(state.get('bear_case', {}))}\n"
            f"<untrusted_news>\n{state.get('news_block', '')}\n</untrusted_news>"
        )
        res = await llm_router.invoke_structured(
            schema=AgentDecisionOutput,
            prompt_version=JUDGE_PROMPT_VERSION,
            system_prompt=JUDGE_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            budget=budget,
            db=db,
            use_cache=use_cache,
            ai_paused=ai_paused,
        )
        log = _serialize_call_log(symbol, "judge", res)
        if res.parsed is None:
            reason = res.error_message or "Judge node degraded to NO_TRADE"
            return {
                "decision": _fallback_decision(symbol, reason),
                "call_logs": [log],
                "errors": [reason],
            }
        return {"decision": res.parsed, "call_logs": [log]}

    async def validate_citations_node(state: DebateState) -> dict[str, Any]:
        decision = state.get("decision") or _fallback_decision(state["symbol"], "Missing decision")
        status, normalized, errors = validate_citations_and_decision(
            decision=decision,
            valid_news_ids=state.get("valid_news_ids", []),
        )
        update: dict[str, Any] = {
            "validation_status": status,
            "decision": normalized,
        }
        if errors:
            update["errors"] = errors
        return update

    workflow = StateGraph(DebateState)
    workflow.add_node("bull", bull_node)
    workflow.add_node("bear", bear_node)
    workflow.add_node("judge", judge_node)
    workflow.add_node("validate_citations", validate_citations_node)

    workflow.add_edge(START, "bull")
    workflow.add_edge(START, "bear")
    workflow.add_edge("bull", "judge")
    workflow.add_edge("bear", "judge")
    workflow.add_edge("judge", "validate_citations")
    workflow.add_edge("validate_citations", END)
    return workflow.compile()
