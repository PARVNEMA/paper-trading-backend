"""LangGraph workflow powered by the Gemini Decisions API.

Topology:
    START -> fetch_news -> judge -> validate_citations -> END

All nodes are pure async functions returning partial state updates.
Framework-agnostic: contains no ``fastapi`` imports.
"""

from __future__ import annotations

import operator
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.domains.agents.nodes.sanitize import format_news_block
from app.domains.agents.nodes.validators import validate_citations_and_decision

if TYPE_CHECKING:
    from langgraph.graph.state import CompiledStateGraph

    from app.domains.agents.gemini_decision_service import GeminiDecisionService
    from app.domains.agents.tools.web_search import StockNewsWebSearchTool


class DecisionState(TypedDict, total=False):
    """Serializable LangGraph state for a single-symbol Gemini Decisions run."""

    run_id: str
    snapshot_id: str
    symbol: str
    company_name: str
    data_status: str
    close_price: str | None
    market_context: str
    fetch_news: bool
    news_limit: int
    news_items: list[dict[str, Any]]
    news_block: str
    valid_news_ids: list[str]
    decision: dict[str, Any]
    decision_scores: dict[str, float] | None
    decision_probabilities: dict[str, Any] | None
    validation_status: str
    tokens_in: int
    tokens_out: int
    latency_ms: int
    judge_status: str
    errors: Annotated[list[str], operator.add]
    call_logs: Annotated[list[dict[str, Any]], operator.add]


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


def build_decision_graph(
    *,
    decision_service: GeminiDecisionService,
    web_search_tool: StockNewsWebSearchTool | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Compile the ``fetch_news -> judge -> validate_citations`` LangGraph workflow."""

    async def fetch_news_node(state: DecisionState) -> dict[str, Any]:
        # Respect pre-fetched news when callers already fetched it (e.g. SSE progress events).
        if "news_block" in state and state.get("news_block") is not None:
            return {}
        if not state.get("fetch_news", True) or web_search_tool is None:
            return {"news_items": [], "news_block": format_news_block([]), "valid_news_ids": []}

        symbol = state["symbol"]
        company_name = state.get("company_name")
        news_limit = state.get("news_limit") or 3
        search_results = await web_search_tool.search_for_symbol(
            symbol,
            company_name=company_name,
            max_results=news_limit,
        )
        sym_news = web_search_tool.to_news_entries(search_results)[:news_limit]
        return {
            "news_items": sym_news,
            "news_block": format_news_block(sym_news),
            "valid_news_ids": [str(item["id"]) for item in sym_news if item.get("id")],
        }

    async def judge_node(state: DecisionState) -> dict[str, Any]:
        symbol = state["symbol"]
        raw_close = state.get("close_price")
        close_dec = Decimal(raw_close) if raw_close is not None else None
        judge_res = await decision_service.judge_direct(
            symbol=symbol,
            market_context=state.get("market_context", ""),
            news_block=state.get("news_block", ""),
            valid_news_ids=state.get("valid_news_ids", []),
            data_status=state.get("data_status", "UNKNOWN"),
            close_price=close_dec,
        )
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
            "tokens_in": judge_res.tokens_in,
            "tokens_out": judge_res.tokens_out,
            "latency_ms": judge_res.latency_ms,
            "judge_status": judge_res.status,
            "call_logs": [log],
        }
        if judge_res.error_message:
            update["errors"] = [judge_res.error_message]
        return update

    async def validate_citations_node(state: DecisionState) -> dict[str, Any]:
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

    workflow = StateGraph(DecisionState)
    workflow.add_node("fetch_news", fetch_news_node)
    workflow.add_node("judge", judge_node)
    workflow.add_node("validate_citations", validate_citations_node)

    workflow.add_edge(START, "fetch_news")
    workflow.add_edge("fetch_news", "judge")
    workflow.add_edge("judge", "validate_citations")
    workflow.add_edge("validate_citations", END)
    return workflow.compile()
