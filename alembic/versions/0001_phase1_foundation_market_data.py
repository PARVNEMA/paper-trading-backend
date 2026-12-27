"""Phase 1 foundation and hardened market data tables.

Revision ID: 0001_phase1_foundation
Revises:
Create Date: 2026-12-25 11:30:00.000000
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa

from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0001_phase1_foundation"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create Phase 1 tables."""
    op.create_table(
        "competitions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("mode", sa.String(length=20), nullable=False),
        sa.Column("starting_capital", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("cost_config_json", sa.JSON(), nullable=False),
        sa.Column("risk_config_json", sa.JSON(), nullable=False),
        sa.Column("blind_mode_enabled", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_competitions_mode", "competitions", ["mode"])
    op.create_index("ix_competitions_name", "competitions", ["name"])
    op.create_index("ix_competitions_status", "competitions", ["status"])

    op.create_table(
        "system_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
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
        "stocks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("company_name", sa.String(length=160), nullable=False),
        sa.Column("exchange", sa.String(length=16), nullable=False),
        sa.Column("sector", sa.String(length=80), nullable=True),
        sa.Column("industry", sa.String(length=120), nullable=True),
        sa.Column("aliases_json", sa.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_benchmark", sa.Boolean(), nullable=False),
        sa.Column("is_index", sa.Boolean(), nullable=False),
        sa.Column("data_status", sa.String(length=20), nullable=False),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("symbol"),
    )
    op.create_index("ix_stocks_is_active", "stocks", ["is_active"])
    op.create_index("ix_stocks_sector", "stocks", ["sector"])
    op.create_index("ix_stocks_symbol", "stocks", ["symbol"], unique=True)

    op.create_table(
        "market_calendar",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("exchange", sa.String(length=16), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("is_trading_day", sa.Boolean(), nullable=False),
        sa.Column("holiday_name", sa.String(length=120), nullable=True),
        sa.Column("session_open_ist", sa.Time(), nullable=False),
        sa.Column("session_close_ist", sa.Time(), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("exchange", "trade_date", name="uq_market_calendar_exchange_date"),
    )
    op.create_index("ix_market_calendar_trade_date", "market_calendar", ["trade_date"])

    op.create_table(
        "universe_constituents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("universe_version", sa.String(length=40), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "universe_version",
            "symbol",
            "effective_from",
            name="uq_universe_constituent_version_symbol_from",
        ),
    )
    op.create_index("ix_universe_constituents_symbol", "universe_constituents", ["symbol"])
    op.create_index("ix_universe_constituents_universe_version", "universe_constituents", ["universe_version"])
    op.create_index("ix_universe_constituents_version_symbol", "universe_constituents", ["universe_version", "symbol"])

    op.create_table(
        "market_candles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("interval", sa.String(length=16), nullable=False),
        sa.Column("candle_date", sa.Date(), nullable=False),
        sa.Column("open_price", sa.Numeric(precision=14, scale=4), nullable=False),
        sa.Column("high_price", sa.Numeric(precision=14, scale=4), nullable=False),
        sa.Column("low_price", sa.Numeric(precision=14, scale=4), nullable=False),
        sa.Column("close_price", sa.Numeric(precision=14, scale=4), nullable=False),
        sa.Column("adj_close", sa.Numeric(precision=14, scale=4), nullable=True),
        sa.Column("volume", sa.BigInteger(), nullable=False),
        sa.Column("dividends", sa.Numeric(precision=14, scale=4), nullable=False),
        sa.Column("stock_splits", sa.Numeric(precision=14, scale=6), nullable=False),
        sa.Column("is_valid", sa.Boolean(), nullable=False),
        sa.Column("has_anomaly", sa.Boolean(), nullable=False),
        sa.Column("anomaly_reason", sa.Text(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider",
            "symbol",
            "interval",
            "candle_date",
            name="uq_market_candles_provider_symbol_interval_date",
        ),
    )
    op.create_index("ix_market_candles_candle_date", "market_candles", ["candle_date"])
    op.create_index("ix_market_candles_symbol", "market_candles", ["symbol"])
    op.create_index("ix_market_candles_symbol_date", "market_candles", ["symbol", "candle_date"])

    op.create_table(
        "market_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("competition_id", sa.Uuid(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("cutoff_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snapshot_hash", sa.String(length=64), nullable=False),
        sa.Column("universe_version", sa.String(length=40), nullable=False),
        sa.Column("data_status", sa.String(length=20), nullable=False),
        sa.Column("symbols_count", sa.Integer(), nullable=False),
        sa.Column("data_warnings_json", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["competition_id"], ["competitions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "competition_id",
            "trade_date",
            "cutoff_utc",
            name="uq_market_snapshots_competition_date_cutoff",
        ),
    )
    op.create_index("ix_market_snapshots_competition_id", "market_snapshots", ["competition_id"])
    op.create_index("ix_market_snapshots_hash", "market_snapshots", ["snapshot_hash"])
    op.create_index("ix_market_snapshots_trade_date", "market_snapshots", ["trade_date"])


def downgrade() -> None:
    """Drop Phase 1 tables in reverse dependency order."""
    op.drop_index("ix_market_snapshots_trade_date", table_name="market_snapshots")
    op.drop_index("ix_market_snapshots_hash", table_name="market_snapshots")
    op.drop_index("ix_market_snapshots_competition_id", table_name="market_snapshots")
    op.drop_table("market_snapshots")

    op.drop_index("ix_market_candles_symbol_date", table_name="market_candles")
    op.drop_index("ix_market_candles_symbol", table_name="market_candles")
    op.drop_index("ix_market_candles_candle_date", table_name="market_candles")
    op.drop_table("market_candles")

    op.drop_index("ix_universe_constituents_version_symbol", table_name="universe_constituents")
    op.drop_index("ix_universe_constituents_universe_version", table_name="universe_constituents")
    op.drop_index("ix_universe_constituents_symbol", table_name="universe_constituents")
    op.drop_table("universe_constituents")

    op.drop_index("ix_market_calendar_trade_date", table_name="market_calendar")
    op.drop_table("market_calendar")

    op.drop_index("ix_stocks_symbol", table_name="stocks")
    op.drop_index("ix_stocks_sector", table_name="stocks")
    op.drop_index("ix_stocks_is_active", table_name="stocks")
    op.drop_table("stocks")

    op.drop_index("ix_system_events_symbol_occurred", table_name="system_events")
    op.drop_index("ix_system_events_source_occurred", table_name="system_events")
    op.drop_index("ix_system_events_symbol", table_name="system_events")
    op.drop_index("ix_system_events_source", table_name="system_events")
    op.drop_index("ix_system_events_severity", table_name="system_events")
    op.drop_index("ix_system_events_event_type", table_name="system_events")
    op.drop_table("system_events")

    op.drop_index("ix_competitions_status", table_name="competitions")
    op.drop_index("ix_competitions_name", table_name="competitions")
    op.drop_index("ix_competitions_mode", table_name="competitions")
    op.drop_table("competitions")
