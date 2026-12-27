"""SQLAlchemy ORM models for the agents domain (Phase 4).

Covers:
- ``LLMResponseCache`` — prompt-hash keyed cache for deterministic replays (0 tokens)
- ``AgentRun`` — top-level execution record for a daily/replay debate run
- ``AgentCallLog`` — per-node LLM telemetry (provider, model, tokens, latency, cache hit)
- ``AgentCandidateDecision`` — Bull/Bear/Judge outputs and citation validation per symbol
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class AgentRunStatus(StrEnum):
    """Lifecycle status of an ``AgentRun``."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    DEGRADED = "DEGRADED"
    PAUSED = "PAUSED"
    FAILED = "FAILED"


class ValidationStatus(StrEnum):
    """Deterministic validation result for a candidate decision."""

    VALID = "VALID"
    INVALID_EVIDENCE = "INVALID_EVIDENCE"
    NO_TRADE = "NO_TRADE"
    SCHEMA_ERROR = "SCHEMA_ERROR"
    SKIPPED = "SKIPPED"


class LLMResponseCache(TimestampMixin, Base):
    """Cached structured LLM outputs keyed by deterministic ``prompt_hash``."""

    __tablename__ = "llm_response_cache"
    __table_args__ = (Index("ix_llm_response_cache_prompt_version", "prompt_version", "schema_name"),)

    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(80), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False)
    schema_name: Mapped[str] = mapped_column(String(64), nullable=False)
    response_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AgentRun(TimestampMixin, Base):
    """Top-level record for an AI scanner + LangGraph debate run on a snapshot."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("ix_agent_runs_competition_trade_date", "competition_id", "trade_date"),
        Index("ix_agent_runs_competition_exec_date", "competition_id", "execution_date"),
    )

    competition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("competitions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("market_snapshots.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    execution_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default=AgentRunStatus.RUNNING.value, index=True)
    candidates_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    llm_calls_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cache_hits_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_in_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_out_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    selected_symbol: Mapped[str | None] = mapped_column(String(32), nullable=True)
    selected_action: Mapped[str | None] = mapped_column(String(20), nullable=True)
    decision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("trading_decisions.id", ondelete="SET NULL"),
        nullable=True,
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentCallLog(TimestampMixin, Base):
    """Per-node LLM call telemetry row attached to an ``AgentRun``."""

    __tablename__ = "agent_call_logs"
    __table_args__ = (Index("ix_agent_call_logs_run_node", "run_id", "node_name"),)

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    node_name: Mapped[str] = mapped_column(String(40), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(80), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    cache_hit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class AgentCandidateDecision(TimestampMixin, Base):
    """Debate artifacts and validated final decision for a single scanned symbol."""

    __tablename__ = "agent_candidate_decisions"
    __table_args__ = (Index("ix_agent_candidate_decisions_run_symbol", "run_id", "symbol"),)

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    scanner_score: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("0"))
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False, default=Decimal("0"))
    thesis: Mapped[str] = mapped_column(Text, nullable=False, default="")
    bull_case_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    bear_case_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    decision_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    cited_news_item_ids_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    validation_status: Mapped[str] = mapped_column(String(24), nullable=False, default=ValidationStatus.NO_TRADE.value)
    errors_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    is_selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
