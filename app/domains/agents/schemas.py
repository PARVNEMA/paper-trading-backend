"""Pydantic v2 schemas for the agents domain (API & strict LLM structured outputs)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

AgentAction = Literal["BUY", "SELL", "HOLD", "NO_TRADE"]


class CaseArgument(BaseModel):
    """Structured Bull or Bear thesis emitted by a debate node."""

    points: list[str] = Field(
        ...,
        min_length=1,
        max_length=5,
        description="Concise evidence-backed argument points grounded in the frozen snapshot.",
    )
    cited_news_item_ids: list[str] = Field(
        default_factory=list,
        description="UUID strings of snapshot news items cited; never invent IDs.",
    )


class AgentDecisionOutput(BaseModel):
    """Strict structured decision emitted by the Judge node."""

    symbol: str = Field(..., description="NSE ticker symbol being evaluated, e.g. TCS.NS.")
    action: AgentAction = Field(..., description="Proposed action; use NO_TRADE when evidence is weak or conflicting.")
    thesis: str = Field(..., min_length=1, max_length=600, description="Concise synthesis explaining the decision.")
    bull_arguments: list[str] = Field(default_factory=list, description="Key upside points considered.")
    bear_arguments: list[str] = Field(default_factory=list, description="Key downside risks considered.")
    invalidating_conditions: list[str] = Field(
        default_factory=list,
        description="Concrete conditions that would invalidate the thesis.",
    )
    cited_news_item_ids: list[str] = Field(
        default_factory=list,
        description="UUID strings of snapshot news items cited; never invent IDs.",
    )
    entry_rule: Literal["NEXT_SESSION_OPEN"] = Field(
        default="NEXT_SESSION_OPEN",
        description="Entry execution rule for paper trading.",
    )
    stop_loss: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description="Protective stop-loss price in INR; mandatory for BUY decisions.",
    )
    target_price: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description="Optional profit target price in INR.",
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Calibrated confidence score between 0.0 and 1.0.",
    )
    uncertainties: list[str] = Field(
        default_factory=list,
        description="Key unknowns or data gaps affecting conviction.",
    )

    @model_validator(mode="after")
    def validate_buy_risk_levels(self) -> AgentDecisionOutput:
        """Require explicit stop_loss on BUY proposals and ensure stop < target."""
        if self.action == "BUY":
            if self.stop_loss is None:
                raise ValueError("BUY decision must include stop_loss")
            if self.target_price is not None and self.target_price <= self.stop_loss:
                raise ValueError("target_price must be greater than stop_loss for BUY")
        return self


class ScannerCandidate(BaseModel):
    """Deterministic scanner output for a ranked candidate symbol."""

    symbol: str
    score: Decimal
    close_price: Decimal | None = None
    rsi_14: Decimal | None = None
    volume_ratio_20: Decimal | None = None
    news_count: int = 0
    reasons: list[str] = Field(default_factory=list)


class AgentRunRequest(BaseModel):
    """Payload to trigger an AI scanner + LangGraph debate run on a frozen snapshot."""

    competition_id: UUID
    snapshot_id: UUID
    execution_date: date
    max_candidates: int | None = Field(default=None, ge=1, le=12)
    use_cache: bool = True
    dry_run: bool = False


class AgentCallLogResponse(BaseModel):
    """Serialized LLM call telemetry row."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    symbol: str
    node_name: str
    provider: str
    model: str
    prompt_version: str
    prompt_hash: str
    cache_hit: bool
    tokens_in: int
    tokens_out: int
    latency_ms: int
    status: str
    error_message: str | None = None
    created_at: datetime


class AgentCandidateDecisionResponse(BaseModel):
    """Serialized candidate debate record."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    symbol: str
    scanner_score: Decimal
    action: str
    confidence: Decimal
    thesis: str
    bull_case_json: dict[str, Any]
    bear_case_json: dict[str, Any]
    decision_json: dict[str, Any]
    cited_news_item_ids_json: list[str]
    validation_status: str
    errors_json: list[str]
    is_selected: bool


class AgentRunResponse(BaseModel):
    """Summary response schema for an ``AgentRun``."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    competition_id: UUID
    snapshot_id: UUID
    trade_date: date
    execution_date: date
    status: str
    llm_calls_count: int
    cache_hits_count: int
    tokens_in_total: int
    tokens_out_total: int
    selected_symbol: str | None = None
    selected_action: str | None = None
    decision_id: UUID | None = None
    error_message: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    created_at: datetime


class AgentRunDetailResponse(AgentRunResponse):
    """Full run detail including scanner candidates, candidate debates, and call logs."""

    candidates_json: list[dict[str, Any]] = Field(default_factory=list)
    candidate_decisions: list[AgentCandidateDecisionResponse] = Field(default_factory=list)
    call_logs: list[AgentCallLogResponse] = Field(default_factory=list)


class SealedDecisionStatusResponse(BaseModel):
    """Safe blind-mode status without leaking the AI's sealed choice."""

    competition_id: UUID
    execution_date: date
    blind_mode_enabled: bool
    ai_decided: bool
    human_submitted: bool
    sealed: bool
    message: str


class RevealedDecisionItem(BaseModel):
    """Revealed AI decision payload returned once blind mode allows disclosure."""

    id: UUID
    symbol: str | None = None
    action: str
    status: str
    confidence: Decimal | None = None
    thesis: str | None = None
    stop_loss: Decimal | None = None
    target_price: Decimal | None = None
    market_snapshot_id: UUID | None = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class BlindDecisionRevealResponse(BaseModel):
    """Response for AI decision lookup respecting blind-mode sealing."""

    competition_id: UUID
    execution_date: date
    blind_mode_enabled: bool
    ai_decided: bool
    human_submitted: bool
    sealed: bool
    decision: RevealedDecisionItem | None = None
    message: str


class AgentEvaluateRequest(BaseModel):
    """Stateless single-symbol AI evaluation request (for direct testing)."""

    symbol: str = Field(..., min_length=1, max_length=32, description="Ticker symbol to evaluate, e.g. TCS.NS.")
    trade_date: date | None = Field(
        default=None,
        description="Optional end date for live price-history fetch (defaults to current UTC date).",
    )
    candle_limit: int = Field(
        default=300,
        ge=20,
        le=1000,
        description="Unused in live 1wk+7d mode (kept for backward compatibility).",
    )
    fetch_news: bool = Field(
        default=True,
        description="When true, fetches live stock news via the web search tool.",
    )
    use_cache: bool = Field(
        default=False,
        description="When true, reads/writes llm_response_cache; default false keeps the call zero-write.",
    )


class AgentEvaluateCallLog(BaseModel):
    """In-memory LLM call telemetry item returned by ``POST /api/v1/agents/evaluate``."""

    symbol: str
    node_name: str
    provider: str
    model: str
    prompt_version: str
    prompt_hash: str
    cache_hit: bool
    tokens_in: int
    tokens_out: int
    latency_ms: int
    status: str
    error_message: str | None = None


class AgentEvaluateResponse(BaseModel):
    """Stateless Bull/Bear debate + Judge evaluation result for a single symbol."""

    symbol: str
    trade_date: date
    data_status: str
    close_price: Decimal | None = None
    period_returns: dict[str, dict[str, Any] | None] = Field(default_factory=dict)
    period_returns_summary: str = ""
    indicators: dict[str, Any] | None = None
    news_count: int = 0
    news_items: list[dict[str, Any]] = Field(default_factory=list)
    bull_case: dict[str, Any] = Field(default_factory=dict)
    bear_case: dict[str, Any] = Field(default_factory=dict)
    decision: dict[str, Any] = Field(default_factory=dict)
    decision_scores: dict[str, float] | None = Field(
        default=None,
        description="Expected ordinal rubric scores returned by the Gemini Decisions API judge.",
    )
    decision_probabilities: dict[str, Any] | None = Field(
        default=None,
        description="Calibrated noul/choice probabilities and gate diagnostics from the Gemini Decisions API judge.",
    )
    validation_status: str
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    call_logs: list[AgentEvaluateCallLog] = Field(default_factory=list)
    llm_calls_count: int = 0
    cache_hits_count: int = 0
    tokens_in_total: int = 0
    tokens_out_total: int = 0


class AgentNewsTestResponse(BaseModel):
    """Diagnostic response showing what the AI web search tool fetches for a symbol."""

    symbol: str
    query: str
    scoped_query: str
    enabled: bool
    trusted_domains: list[str] = Field(default_factory=list)
    raw_count: int = 0
    filtered_out_count: int = 0
    filtered_out_sample: list[dict[str, str]] = Field(default_factory=list)
    accepted_count: int = 0
    articles: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None
