"""Phase 4: LLM response cache, agent runs, call logs, and candidate decisions.

Revision ID: 0004_phase4_agents_llm
Revises: 0003_phase3_news_snapshots
Create Date: 2026-12-25
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa

from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0004_phase4_agents_llm"
down_revision: str | None = "0003_phase3_news_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "llm_response_cache",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("prompt_hash", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=80), nullable=False),
        sa.Column("prompt_version", sa.String(length=40), nullable=False),
        sa.Column("schema_name", sa.String(length=64), nullable=False),
        sa.Column("response_json", sa.JSON(), nullable=False),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("prompt_hash", name="uq_llm_response_cache_prompt_hash"),
    )
    op.create_index("ix_llm_response_cache_prompt_hash", "llm_response_cache", ["prompt_hash"])
    op.create_index(
        "ix_llm_response_cache_prompt_version",
        "llm_response_cache",
        ["prompt_version", "schema_name"],
    )

    op.create_table(
        "agent_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("competition_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("execution_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("candidates_json", sa.JSON(), nullable=False),
        sa.Column("llm_calls_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("cache_hits_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("tokens_in_total", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("tokens_out_total", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("selected_symbol", sa.String(length=32), nullable=True),
        sa.Column("selected_action", sa.String(length=20), nullable=True),
        sa.Column("decision_id", sa.Uuid(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["competition_id"], ["competitions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["market_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["decision_id"], ["trading_decisions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_runs_competition_id", "agent_runs", ["competition_id"])
    op.create_index("ix_agent_runs_snapshot_id", "agent_runs", ["snapshot_id"])
    op.create_index("ix_agent_runs_status", "agent_runs", ["status"])
    op.create_index("ix_agent_runs_competition_trade_date", "agent_runs", ["competition_id", "trade_date"])
    op.create_index("ix_agent_runs_competition_exec_date", "agent_runs", ["competition_id", "execution_date"])

    op.create_table(
        "agent_call_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("node_name", sa.String(length=40), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=80), nullable=False),
        sa.Column("prompt_version", sa.String(length=40), nullable=False),
        sa.Column("prompt_hash", sa.String(length=64), nullable=False),
        sa.Column("cache_hit", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_call_logs_run_id", "agent_call_logs", ["run_id"])
    op.create_index("ix_agent_call_logs_run_node", "agent_call_logs", ["run_id", "node_name"])

    op.create_table(
        "agent_candidate_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("scanner_score", sa.Numeric(precision=8, scale=4), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column("thesis", sa.Text(), nullable=False),
        sa.Column("bull_case_json", sa.JSON(), nullable=False),
        sa.Column("bear_case_json", sa.JSON(), nullable=False),
        sa.Column("decision_json", sa.JSON(), nullable=False),
        sa.Column("cited_news_item_ids_json", sa.JSON(), nullable=False),
        sa.Column("validation_status", sa.String(length=24), nullable=False),
        sa.Column("errors_json", sa.JSON(), nullable=False),
        sa.Column("is_selected", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_candidate_decisions_run_id", "agent_candidate_decisions", ["run_id"])
    op.create_index("ix_agent_candidate_decisions_symbol", "agent_candidate_decisions", ["symbol"])
    op.create_index(
        "ix_agent_candidate_decisions_run_symbol",
        "agent_candidate_decisions",
        ["run_id", "symbol"],
    )


def downgrade() -> None:
    op.drop_index("ix_agent_candidate_decisions_run_symbol", table_name="agent_candidate_decisions")
    op.drop_index("ix_agent_candidate_decisions_symbol", table_name="agent_candidate_decisions")
    op.drop_index("ix_agent_candidate_decisions_run_id", table_name="agent_candidate_decisions")
    op.drop_table("agent_candidate_decisions")

    op.drop_index("ix_agent_call_logs_run_node", table_name="agent_call_logs")
    op.drop_index("ix_agent_call_logs_run_id", table_name="agent_call_logs")
    op.drop_table("agent_call_logs")

    op.drop_index("ix_agent_runs_competition_exec_date", table_name="agent_runs")
    op.drop_index("ix_agent_runs_competition_trade_date", table_name="agent_runs")
    op.drop_index("ix_agent_runs_status", table_name="agent_runs")
    op.drop_index("ix_agent_runs_snapshot_id", table_name="agent_runs")
    op.drop_index("ix_agent_runs_competition_id", table_name="agent_runs")
    op.drop_table("agent_runs")

    op.drop_index("ix_llm_response_cache_prompt_version", table_name="llm_response_cache")
    op.drop_index("ix_llm_response_cache_prompt_hash", table_name="llm_response_cache")
    op.drop_table("llm_response_cache")
