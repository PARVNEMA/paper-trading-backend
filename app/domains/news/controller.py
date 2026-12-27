"""Controller owning transaction boundaries for news endpoints."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.news.crud import news_crud
from app.domains.news.exceptions import NewsItemNotFoundException
from app.domains.news.service import NewsService, build_news_item_response

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.domains.news.schemas import NewsItemResponse, NewsSyncRequest, NewsSyncResponse


class NewsController:
    """Thin orchestration layer between FastAPI router and ``NewsService``."""

    def __init__(self, service: NewsService | None = None) -> None:
        self.service = service or NewsService()

    async def sync_news(self, db: AsyncSession, *, payload: NewsSyncRequest) -> NewsSyncResponse:
        """Sync RSS feeds and commit all items/links/events atomically."""
        result = await self.service.sync_feeds(
            db,
            feed_urls=payload.feed_urls,
            max_items_per_feed=payload.max_items_per_feed,
            similarity_threshold=payload.similarity_threshold,
        )
        await db.commit()
        return result

    async def list_news(
        self,
        db: AsyncSession,
        *,
        symbol: str | None = None,
        cutoff_utc: datetime | None = None,
        lookback_hours: int | None = None,
        include_duplicates: bool = False,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[NewsItemResponse], int]:
        """List news items with optional symbol filter and point-in-time cutoff."""
        items, total = await news_crud.list_filtered(
            db,
            symbol=symbol,
            cutoff_utc=cutoff_utc,
            lookback_hours=lookback_hours,
            include_duplicates=include_duplicates,
            skip=skip,
            limit=limit,
        )
        links_map = await news_crud.get_entity_links_map(db, [item.id for item in items])
        responses = [build_news_item_response(item, links_map.get(item.id, [])) for item in items]
        return responses, total

    async def get_news_item(self, db: AsyncSession, *, news_id: UUID) -> NewsItemResponse:
        """Fetch a single news item with its linked stock entities."""
        item = await news_crud.get(db, news_id)
        if item is None:
            raise NewsItemNotFoundException(str(news_id))
        links_map = await news_crud.get_entity_links_map(db, [item.id])
        return build_news_item_response(item, links_map.get(item.id, []))


news_controller = NewsController()
