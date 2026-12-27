"""SQLAlchemy ORM models for the news domain.

Covers:
- ``NewsItem`` — deduplicated, sanitized RSS articles with explicit timestamps
- ``NewsEntityLink`` — deterministic mapping of articles to tracked NSE symbols
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class EntityMatchMethod(StrEnum):
    """How a news article was linked to a stock symbol."""

    EXACT_SYMBOL = "EXACT_SYMBOL"
    COMPANY_NAME = "COMPANY_NAME"
    ALIAS = "ALIAS"
    FUZZY_TITLE = "FUZZY_TITLE"


class NewsItem(TimestampMixin, Base):
    """Sanitized RSS news item stored with explicit point-in-time timestamps."""

    __tablename__ = "news_items"
    __table_args__ = (
        UniqueConstraint("article_url", name="uq_news_items_canonical_url"),
        Index("ix_news_items_published_fetched", "published_at", "fetched_at"),
    )

    source_name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    source_url: Mapped[str] = mapped_column(String(500), nullable=False)
    article_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        index=True,
    )
    timestamp_missing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    is_duplicate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("news_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    raw_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class NewsEntityLink(TimestampMixin, Base):
    """Mapping between a ``NewsItem`` and a tracked stock symbol."""

    __tablename__ = "news_entity_links"
    __table_args__ = (
        UniqueConstraint("news_item_id", "symbol", name="uq_news_entity_links_item_symbol"),
        Index("ix_news_entity_links_symbol_item", "symbol", "news_item_id"),
    )

    news_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("news_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    match_method: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False, default=Decimal("1.0000"))
