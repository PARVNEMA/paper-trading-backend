"""Async SQLAlchemy CRUD repository for news items and entity links."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, delete, func, or_, select

from app.crud.base import CRUDBase
from app.domains.analysis.models import SnapshotNewsItem
from app.domains.news.models import NewsEntityLink, NewsItem
from app.domains.news.schemas import NewsItemCreateDTO

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


class CRUDNewsItem(CRUDBase[NewsItem, NewsItemCreateDTO, NewsItemCreateDTO]):
    """Async repository for ``NewsItem`` with strict point-in-time queries."""

    async def get_by_url(self, db: AsyncSession, canonical_url: str) -> NewsItem | None:
        stmt = select(NewsItem).where(NewsItem.article_url == canonical_url)
        result = await db.execute(stmt)
        return result.scalars().first()

    async def list_recent_titles(
        self,
        db: AsyncSession,
        *,
        since_utc: datetime,
        limit: int = 500,
    ) -> list[tuple[UUID, str]]:
        """Return ``(id, title)`` pairs for non-duplicate items since ``since_utc``."""
        stmt = (
            select(NewsItem.id, NewsItem.title)
            .where(NewsItem.is_duplicate.is_(False), NewsItem.fetched_at >= since_utc)
            .order_by(NewsItem.fetched_at.desc())
            .limit(limit)
        )
        rows = (await db.execute(stmt)).all()
        return [(row[0], row[1]) for row in rows]

    async def create_item(
        self,
        db: AsyncSession,
        *,
        dto: NewsItemCreateDTO,
        commit: bool = False,
    ) -> NewsItem:
        obj = NewsItem(**dto.model_dump())
        db.add(obj)
        if commit:
            await db.commit()
            await db.refresh(obj)
        else:
            await db.flush()
        return obj

    async def add_entity_link(
        self,
        db: AsyncSession,
        *,
        link: NewsEntityLink,
        commit: bool = False,
    ) -> NewsEntityLink:
        db.add(link)
        if commit:
            await db.commit()
            await db.refresh(link)
        else:
            await db.flush()
        return link

    async def get_entity_links_map(
        self,
        db: AsyncSession,
        news_ids: Sequence[UUID],
    ) -> dict[UUID, list[NewsEntityLink]]:
        if not news_ids:
            return {}
        stmt = select(NewsEntityLink).where(NewsEntityLink.news_item_id.in_(news_ids))
        rows = list((await db.execute(stmt)).scalars().all())
        grouped: dict[UUID, list[NewsEntityLink]] = {}
        for row in rows:
            grouped.setdefault(row.news_item_id, []).append(row)
        return grouped

    async def list_filtered(
        self,
        db: AsyncSession,
        *,
        cutoff_utc: datetime | None = None,
        lookback_hours: int | None = None,
        symbol: str | None = None,
        include_duplicates: bool = False,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[NewsItem], int]:
        """List news items with optional symbol filter and strict point-in-time cutoff.

        When ``cutoff_utc`` is set, enforces BOTH:
        - ``fetched_at <= cutoff_utc``
        - ``published_at <= cutoff_utc`` (or ``published_at IS NULL`` if feed omitted timestamp)
        """
        conditions: list[ColumnElement[bool]] = []
        if not include_duplicates:
            conditions.append(NewsItem.is_duplicate.is_(False))
        if cutoff_utc is not None:
            conditions.append(NewsItem.fetched_at <= cutoff_utc)
            conditions.append(or_(NewsItem.published_at.is_(None), NewsItem.published_at <= cutoff_utc))
            if lookback_hours is not None and lookback_hours > 0:
                lower_bound = cutoff_utc - timedelta(hours=lookback_hours)
                conditions.append(
                    or_(
                        NewsItem.published_at >= lower_bound,
                        (NewsItem.published_at.is_(None) & (NewsItem.fetched_at >= lower_bound)),
                    )
                )

        if symbol:
            normalized = symbol.upper()
            subq = select(NewsEntityLink.news_item_id).where(NewsEntityLink.symbol == normalized)
            conditions.append(NewsItem.id.in_(subq))

        items_stmt = (
            select(NewsItem)
            .where(*conditions)
            .order_by(NewsItem.published_at.desc().nullslast(), NewsItem.fetched_at.desc())
            .offset(skip)
            .limit(limit)
        )
        count_stmt = select(func.count()).select_from(NewsItem).where(*conditions)

        items = list((await db.execute(items_stmt)).scalars().all())
        total = int((await db.execute(count_stmt)).scalar_one())
        return items, total

    async def list_as_of_for_snapshot(
        self,
        db: AsyncSession,
        *,
        cutoff_utc: datetime,
        lookback_hours: int,
        symbols: Sequence[str] | None = None,
        limit: int = 200,
    ) -> list[NewsItem]:
        """Return deterministic non-duplicate news items visible at ``cutoff_utc``.

        Items without a reliable ``published_at`` are still bounded by ``fetched_at <= cutoff_utc``.
        """
        lower_bound = cutoff_utc - timedelta(hours=lookback_hours)
        conditions = [
            NewsItem.is_duplicate.is_(False),
            NewsItem.fetched_at <= cutoff_utc,
            or_(NewsItem.published_at.is_(None), NewsItem.published_at <= cutoff_utc),
            or_(
                NewsItem.published_at >= lower_bound,
                (NewsItem.published_at.is_(None) & (NewsItem.fetched_at >= lower_bound)),
            ),
        ]
        if symbols:
            normalized = [s.upper() for s in symbols]
            subq = select(NewsEntityLink.news_item_id).where(NewsEntityLink.symbol.in_(normalized))
            conditions.append(NewsItem.id.in_(subq))

        stmt = (
            select(NewsItem)
            .where(*conditions)
            .order_by(NewsItem.published_at.asc().nullslast(), NewsItem.article_url.asc())
            .limit(limit)
        )
        return list((await db.execute(stmt)).scalars().all())

    async def delete_unpinned_older_than(
        self,
        db: AsyncSession,
        *,
        cutoff_utc: datetime,
    ) -> int:
        """Delete news items fetched before ``cutoff_utc`` not referenced by any snapshot."""
        pinned_subq = select(SnapshotNewsItem.news_item_id)
        stmt = delete(NewsItem).where(
            NewsItem.fetched_at < cutoff_utc,
            NewsItem.id.not_in(pinned_subq),
        )
        result = await db.execute(stmt)
        await db.flush()
        return int(result.rowcount or 0)


news_crud = CRUDNewsItem(NewsItem)
