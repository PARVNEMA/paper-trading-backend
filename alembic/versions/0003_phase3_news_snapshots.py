"""Phase 3: free RSS news items, entity links, and frozen snapshot payloads.

Revision ID: 0003_phase3_news_snapshots
Revises: 0002_phase2_trading_replay
Create Date: 2026-12-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_phase3_news_snapshots"
down_revision: str | None = "0002_phase2_trading_replay"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "news_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("source_name", sa.String(length=120), nullable=False),
        sa.Column("source_url", sa.String(length=500), nullable=False),
        sa.Column("article_url", sa.String(length=1000), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("timestamp_missing", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("is_duplicate", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("duplicate_of_id", sa.Uuid(), nullable=True),
        sa.Column("raw_metadata_json", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["duplicate_of_id"], ["news_items.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("article_url", name="uq_news_items_canonical_url"),
    )
    op.create_index("ix_news_items_source_name", "news_items", ["source_name"])
    op.create_index("ix_news_items_published_at", "news_items", ["published_at"])
    op.create_index("ix_news_items_fetched_at", "news_items", ["fetched_at"])
    op.create_index("ix_news_items_content_hash", "news_items", ["content_hash"])
    op.create_index("ix_news_items_is_duplicate", "news_items", ["is_duplicate"])
    op.create_index("ix_news_items_published_fetched", "news_items", ["published_at", "fetched_at"])

    op.create_table(
        "news_entity_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("news_item_id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("match_method", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=False),
        sa.ForeignKeyConstraint(["news_item_id"], ["news_items.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("news_item_id", "symbol", name="uq_news_entity_links_item_symbol"),
    )
    op.create_index("ix_news_entity_links_news_item_id", "news_entity_links", ["news_item_id"])
    op.create_index("ix_news_entity_links_symbol", "news_entity_links", ["symbol"])
    op.create_index("ix_news_entity_links_symbol_item", "news_entity_links", ["symbol", "news_item_id"])

    op.create_table(
        "snapshot_asset_states",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=True),
        sa.Column("close_price", sa.Numeric(precision=14, scale=4), nullable=True),
        sa.Column("data_status", sa.String(length=20), nullable=False),
        sa.Column("indicators_json", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["market_snapshots.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("snapshot_id", "symbol", name="uq_snapshot_asset_states_snapshot_symbol"),
    )
    op.create_index("ix_snapshot_asset_states_snapshot_id", "snapshot_asset_states", ["snapshot_id"])
    op.create_index("ix_snapshot_asset_states_symbol", "snapshot_asset_states", ["symbol"])
    op.create_index(
        "ix_snapshot_asset_states_snapshot_symbol",
        "snapshot_asset_states",
        ["snapshot_id", "symbol"],
    )

    op.create_table(
        "snapshot_news_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("news_item_id", sa.Uuid(), nullable=False),
        sa.Column("linked_symbols_json", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["market_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["news_item_id"], ["news_items.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("snapshot_id", "news_item_id", name="uq_snapshot_news_items_snapshot_news"),
    )
    op.create_index("ix_snapshot_news_items_snapshot_id", "snapshot_news_items", ["snapshot_id"])
    op.create_index("ix_snapshot_news_items_news_item_id", "snapshot_news_items", ["news_item_id"])
    op.create_index("ix_snapshot_news_items_snapshot", "snapshot_news_items", ["snapshot_id"])


def downgrade() -> None:
    op.drop_index("ix_snapshot_news_items_snapshot", table_name="snapshot_news_items")
    op.drop_index("ix_snapshot_news_items_news_item_id", table_name="snapshot_news_items")
    op.drop_index("ix_snapshot_news_items_snapshot_id", table_name="snapshot_news_items")
    op.drop_table("snapshot_news_items")

    op.drop_index("ix_snapshot_asset_states_snapshot_symbol", table_name="snapshot_asset_states")
    op.drop_index("ix_snapshot_asset_states_symbol", table_name="snapshot_asset_states")
    op.drop_index("ix_snapshot_asset_states_snapshot_id", table_name="snapshot_asset_states")
    op.drop_table("snapshot_asset_states")

    op.drop_index("ix_news_entity_links_symbol_item", table_name="news_entity_links")
    op.drop_index("ix_news_entity_links_symbol", table_name="news_entity_links")
    op.drop_index("ix_news_entity_links_news_item_id", table_name="news_entity_links")
    op.drop_table("news_entity_links")

    op.drop_index("ix_news_items_published_fetched", table_name="news_items")
    op.drop_index("ix_news_items_is_duplicate", table_name="news_items")
    op.drop_index("ix_news_items_content_hash", table_name="news_items")
    op.drop_index("ix_news_items_fetched_at", table_name="news_items")
    op.drop_index("ix_news_items_published_at", table_name="news_items")
    op.drop_index("ix_news_items_source_name", table_name="news_items")
    op.drop_table("news_items")
