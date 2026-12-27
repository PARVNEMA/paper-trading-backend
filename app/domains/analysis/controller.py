"""Controller owning transaction boundaries for frozen snapshot routes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.analysis.crud import snapshot_crud
from app.domains.analysis.exceptions import SnapshotNotFoundException
from app.domains.analysis.schemas import (
    SnapshotCreateRequest,
    SnapshotDetailResponse,
    SnapshotNewsItemResponse,
    SnapshotResponse,
)
from app.domains.analysis.service import SnapshotBuilder

if TYPE_CHECKING:
    from datetime import date
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


class AnalysisController:
    """Thin orchestration layer owning transaction commits for snapshot endpoints."""

    def __init__(self, builder: SnapshotBuilder | None = None) -> None:
        self.builder = builder or SnapshotBuilder()

    async def create_snapshot(
        self,
        db: AsyncSession,
        *,
        payload: SnapshotCreateRequest,
    ) -> SnapshotDetailResponse:
        """Build (or return existing) frozen point-in-time snapshot atomically."""
        result = await self.builder.build_snapshot(
            db,
            competition_id=payload.competition_id,
            trade_date=payload.trade_date,
            cutoff_utc=payload.cutoff_utc,
            symbols=payload.symbols,
            lookback_hours=payload.lookback_hours,
            candle_limit=payload.candle_limit,
        )
        await db.commit()
        return result

    async def list_snapshots(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID | None = None,
        trade_date: date | None = None,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[SnapshotResponse], int]:
        items, total = await snapshot_crud.list_filtered(
            db,
            competition_id=competition_id,
            trade_date=trade_date,
            skip=skip,
            limit=limit,
        )
        return [SnapshotResponse.model_validate(item) for item in items], total

    async def get_snapshot(self, db: AsyncSession, *, snapshot_id: UUID) -> SnapshotDetailResponse:
        snapshot = await snapshot_crud.get(db, snapshot_id)
        if snapshot is None:
            raise SnapshotNotFoundException(str(snapshot_id))
        return await self.builder.get_snapshot_detail(db, snapshot=snapshot)

    async def list_snapshot_news(
        self,
        db: AsyncSession,
        *,
        snapshot_id: UUID,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[SnapshotNewsItemResponse], int]:
        snapshot = await snapshot_crud.get(db, snapshot_id)
        if snapshot is None:
            raise SnapshotNotFoundException(str(snapshot_id))
        rows, total = await snapshot_crud.list_snapshot_news(
            db,
            snapshot_id=snapshot_id,
            skip=skip,
            limit=limit,
        )
        responses = [
            SnapshotNewsItemResponse(
                news_item_id=news.id,
                source_name=news.source_name,
                article_url=news.article_url,
                title=news.title,
                summary=news.summary,
                published_at=news.published_at,
                fetched_at=news.fetched_at,
                timestamp_missing=news.timestamp_missing,
                linked_symbols=link.linked_symbols_json,
            )
            for link, news in rows
        ]
        return responses, total


analysis_controller = AnalysisController()
