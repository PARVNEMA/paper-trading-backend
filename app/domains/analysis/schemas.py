"""Pydantic v2 schemas for frozen point-in-time snapshots."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SnapshotCreateRequest(BaseModel):
    """Request payload to freeze a point-in-time snapshot for a competition."""

    competition_id: UUID
    trade_date: date
    cutoff_utc: datetime = Field(description="Timezone-aware UTC cutoff; excludes data published/fetched after this.")
    symbols: list[str] | None = Field(
        default=None,
        description="Optional explicit symbol list; defaults to active universe + benchmark + index.",
    )
    lookback_hours: int = Field(default=72, ge=1, le=720)
    candle_limit: int = Field(default=300, ge=20, le=1000)


class SnapshotAssetStateResponse(BaseModel):
    """Frozen per-symbol candle & indicator summary."""

    model_config = ConfigDict(from_attributes=True)

    symbol: str
    as_of_date: date | None
    close_price: Decimal | None
    data_status: str
    indicators_json: dict[str, Any] = Field(default_factory=dict)


class SnapshotNewsItemResponse(BaseModel):
    """Pinned news article belonging to a frozen snapshot."""

    news_item_id: UUID
    source_name: str
    article_url: str
    title: str
    summary: str | None = None
    published_at: datetime | None = None
    fetched_at: datetime
    timestamp_missing: bool
    linked_symbols: list[str] = Field(default_factory=list)


class SnapshotResponse(BaseModel):
    """Summary metadata for a frozen point-in-time snapshot."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    competition_id: UUID
    trade_date: date
    cutoff_utc: datetime
    snapshot_hash: str
    universe_version: str
    data_status: str
    symbols_count: int
    data_warnings_json: list[str] = Field(default_factory=list)
    created_at: datetime


class SnapshotDetailResponse(SnapshotResponse):
    """Full frozen snapshot including asset states and pinned news count."""

    news_count: int
    assets: list[SnapshotAssetStateResponse] = Field(default_factory=list)
    news_ids: list[UUID] = Field(default_factory=list)
