"""SQLAlchemy ORM models for frozen snapshot payloads (analysis domain).

Reuses ``MarketSnapshot`` from ``app/domains/market_data/models.py`` and stores
immutable per-symbol indicator state and pinned news references.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, Date, ForeignKey, Index, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class SnapshotAssetState(TimestampMixin, Base):
    """Frozen per-symbol price & indicator state inside a ``MarketSnapshot``."""

    __tablename__ = "snapshot_asset_states"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "symbol", name="uq_snapshot_asset_states_snapshot_symbol"),
        Index("ix_snapshot_asset_states_snapshot_symbol", "snapshot_id", "symbol"),
    )

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("market_snapshots.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    as_of_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    close_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    data_status: Mapped[str] = mapped_column(String(20), nullable=False)
    indicators_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class SnapshotNewsItem(TimestampMixin, Base):
    """Immutable join row pinning a ``NewsItem`` to a ``MarketSnapshot``."""

    __tablename__ = "snapshot_news_items"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "news_item_id", name="uq_snapshot_news_items_snapshot_news"),
        Index("ix_snapshot_news_items_snapshot", "snapshot_id"),
    )

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("market_snapshots.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    news_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("news_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    linked_symbols_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
