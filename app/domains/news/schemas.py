"""Pydantic v2 schemas for the news domain."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class NewsEntityLinkResponse(BaseModel):
    """Stock entity linked to a news article."""

    model_config = ConfigDict(from_attributes=True)

    symbol: str
    match_method: str
    confidence: Decimal


class NewsItemResponse(BaseModel):
    """Public representation of an ingested RSS news article."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    source_name: str
    source_url: str
    article_url: str
    title: str
    summary: str | None = None
    published_at: datetime | None = None
    fetched_at: datetime
    timestamp_missing: bool
    content_hash: str
    is_duplicate: bool
    duplicate_of_id: UUID | None = None
    entity_links: list[NewsEntityLinkResponse] = Field(default_factory=list)


class NewsSyncRequest(BaseModel):
    """Payload to trigger RSS news ingestion."""

    feed_urls: list[str] | None = Field(
        default=None,
        description="Optional explicit RSS feed URLs. Uses configured defaults if omitted.",
    )
    max_items_per_feed: int | None = Field(default=None, ge=1, le=100)
    similarity_threshold: float | None = Field(default=None, ge=50.0, le=100.0)


class NewsSourceSummary(BaseModel):
    """Per-feed ingestion outcome."""

    feed_url: str
    source_name: str
    fetched: int
    inserted: int
    duplicates_url: int
    duplicates_fuzzy: int
    error: str | None = None


class NewsSyncResponse(BaseModel):
    """Summary returned after syncing RSS feeds."""

    feeds_requested: int
    feeds_succeeded: int
    feeds_failed: int
    total_fetched: int
    total_inserted: int
    total_duplicates_url: int
    total_duplicates_fuzzy: int
    entity_links_created: int
    warnings: list[str] = Field(default_factory=list)
    sources: list[NewsSourceSummary] = Field(default_factory=list)
    completed_at: datetime


class NewsItemCreateDTO(BaseModel):
    """Internal validated DTO used by CRUD when inserting a news item."""

    source_name: str
    source_url: str
    article_url: str
    title: str
    summary: str | None = None
    published_at: datetime | None = None
    fetched_at: datetime
    timestamp_missing: bool = False
    content_hash: str
    is_duplicate: bool = False
    duplicate_of_id: UUID | None = None
    raw_metadata_json: dict[str, Any] = Field(default_factory=dict)
