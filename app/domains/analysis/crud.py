"""Async SQLAlchemy CRUD repository for frozen snapshots."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import func, select

from app.domains.analysis.models import SnapshotAssetState
from app.domains.market_data.models import MarketCandle, MarketSnapshot

if TYPE_CHECKING:
    from datetime import date, datetime
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


class CRUDSnapshot:
    """Repository for immutable ``MarketSnapshot`` records and their pinned contents."""

    async def get(self, db: AsyncSession, snapshot_id: UUID) -> MarketSnapshot | None:
        return await db.get(MarketSnapshot, snapshot_id)

    async def get_by_key(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID,
        trade_date: date,
        cutoff_utc: datetime,
    ) -> MarketSnapshot | None:
        stmt = select(MarketSnapshot).where(
            MarketSnapshot.competition_id == competition_id,
            MarketSnapshot.trade_date == trade_date,
            MarketSnapshot.cutoff_utc == cutoff_utc,
        )
        result = await db.execute(stmt)
        return result.scalars().first()

    async def list_filtered(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID | None = None,
        trade_date: date | None = None,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[MarketSnapshot], int]:
        conditions = []
        if competition_id is not None:
            conditions.append(MarketSnapshot.competition_id == competition_id)
        if trade_date is not None:
            conditions.append(MarketSnapshot.trade_date == trade_date)

        items_stmt = (
            select(MarketSnapshot)
            .where(*conditions)
            .order_by(MarketSnapshot.trade_date.desc(), MarketSnapshot.cutoff_utc.desc())
            .offset(skip)
            .limit(limit)
        )
        count_stmt = select(func.count()).select_from(MarketSnapshot).where(*conditions)

        items = list((await db.execute(items_stmt)).scalars().all())
        total = int((await db.execute(count_stmt)).scalar_one())
        return items, total

    async def get_assets(self, db: AsyncSession, snapshot_id: UUID) -> list[SnapshotAssetState]:
        stmt = (
            select(SnapshotAssetState)
            .where(SnapshotAssetState.snapshot_id == snapshot_id)
            .order_by(SnapshotAssetState.symbol.asc())
        )
        return list((await db.execute(stmt)).scalars().all())

    async def get_candles_as_of(
        self,
        db: AsyncSession,
        *,
        symbol: str,
        trade_date: date,
        cutoff_utc: datetime,
        limit: int = 300,
    ) -> list[MarketCandle]:
        """Load valid candles up to ``trade_date`` that were fetched by ``cutoff_utc``."""
        stmt = (
            select(MarketCandle)
            .where(
                MarketCandle.symbol == symbol.upper(),
                MarketCandle.interval == "1d",
                MarketCandle.is_valid.is_(True),
                MarketCandle.candle_date <= trade_date,
                MarketCandle.fetched_at <= cutoff_utc,
            )
            .order_by(MarketCandle.candle_date.desc())
            .limit(limit)
        )
        rows = list((await db.execute(stmt)).scalars().all())
        rows.reverse()
        return rows


snapshot_crud = CRUDSnapshot()
