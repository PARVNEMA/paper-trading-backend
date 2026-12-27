"""Create nifty50_quotes table for DB-cached NIFTY 50 latest prices.

Revision ID: 0006_add_nifty50_quotes
Revises: 0005_create_users_table
Create Date: 2026-12-26
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa

from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0006_add_nifty50_quotes"
down_revision: str | None = "0005_create_users_table"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create nifty50_quotes table."""
    op.create_table(
        "nifty50_quotes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("company_name", sa.String(length=160), nullable=False),
        sa.Column("sector", sa.String(length=80), nullable=True),
        sa.Column("price", sa.Numeric(precision=14, scale=4), nullable=True),
        sa.Column("previous_close", sa.Numeric(precision=14, scale=4), nullable=True),
        sa.Column("change_pct", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("volume", sa.BigInteger(), nullable=True),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data_status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("symbol", name="uq_nifty50_quotes_symbol"),
    )
    op.create_index("ix_nifty50_quotes_symbol", "nifty50_quotes", ["symbol"], unique=True)
    op.create_index("ix_nifty50_quotes_sector", "nifty50_quotes", ["sector"], unique=False)


def downgrade() -> None:
    """Drop nifty50_quotes table."""
    op.drop_index("ix_nifty50_quotes_sector", table_name="nifty50_quotes")
    op.drop_index("ix_nifty50_quotes_symbol", table_name="nifty50_quotes")
    op.drop_table("nifty50_quotes")
