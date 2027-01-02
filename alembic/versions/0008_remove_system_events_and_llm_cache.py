"""Drop system_events and llm_response_cache tables.

Revision ID: 0008_remove_system_events_and_llm_cache
Revises: 0007_remove_news_tables
Create Date: 2027-01-02
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa

from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0008_remove_system_events_and_llm_cache"
down_revision: str | None = "0007_remove_news_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop removed audit and LLM cache tables."""
    op.drop_index("ix_llm_response_cache_prompt_version", table_name="llm_response_cache")
    op.drop_index("ix_llm_response_cache_prompt_hash", table_name="llm_response_cache")
    op.drop_table("llm_response_cache")

    op.drop_index("ix_system_events_symbol_occurred", table_name="system_events")
    op.drop_index("ix_system_events_source_occurred", table_name="system_events")
    op.drop_index("ix_system_events_symbol", table_name="system_events")
    op.drop_index("ix_system_events_source", table_name="system_events")
    op.drop_index("ix_system_events_severity", table_name="system_events")
    op.drop_index("ix_system_events_event_type", table_name="system_events")
    op.drop_table("system_events")


def downgrade() -> None:
    """Recreate system_events and llm_response_cache tables."""
    op.create_table(
        "system_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("details_json", sa.JSON(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_system_events_event_type", "system_events", ["event_type"])
    op.create_index("ix_system_events_severity", "system_events", ["severity"])
    op.create_index("ix_system_events_source", "system_events", ["source"])
    op.create_index("ix_system_events_symbol", "system_events", ["symbol"])
    op.create_index("ix_system_events_source_occurred", "system_events", ["source", "occurred_at"])
    op.create_index("ix_system_events_symbol_occurred", "system_events", ["symbol", "occurred_at"])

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
        sa.Column("tokens_in", sa.Integer(), nullable=False),
        sa.Column("tokens_out", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("prompt_hash"),
    )
    op.create_index("ix_llm_response_cache_prompt_hash", "llm_response_cache", ["prompt_hash"])
    op.create_index("ix_llm_response_cache_prompt_version", "llm_response_cache", ["prompt_version", "schema_name"])
