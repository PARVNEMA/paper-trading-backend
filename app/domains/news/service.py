"""Framework-agnostic news ingestion, deduplication, and entity-linking service."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from app.core.config import get_settings
from app.domains.market_data.crud import stock_crud
from app.domains.market_data.universe import NIFTY50_SEED
from app.domains.news.crud import news_crud
from app.domains.news.dedup import canonicalize_url, compute_content_hash, find_fuzzy_duplicate, sanitize_text
from app.domains.news.entity_linker import link_entities
from app.domains.news.models import NewsEntityLink
from app.domains.news.providers.rss_provider import RssFeedProvider
from app.domains.news.schemas import (
    NewsEntityLinkResponse,
    NewsItemCreateDTO,
    NewsItemResponse,
    NewsSourceSummary,
    NewsSyncResponse,
)
from app.domains.system_events.crud import system_event_crud
from app.domains.system_events.models import EventSeverity

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.domains.news.entity_linker import StockEntityLike
    from app.domains.news.models import NewsItem
    from app.domains.news.providers.base import NewsFeedProvider

logger = logging.getLogger(__name__)


def build_news_item_response(item: NewsItem, links: list[NewsEntityLink]) -> NewsItemResponse:
    """Convert ORM ``NewsItem`` + its ``NewsEntityLink`` rows to ``NewsItemResponse``."""
    return NewsItemResponse(
        id=item.id,
        source_name=item.source_name,
        source_url=item.source_url,
        article_url=item.article_url,
        title=item.title,
        summary=item.summary,
        published_at=item.published_at,
        fetched_at=item.fetched_at,
        timestamp_missing=item.timestamp_missing,
        content_hash=item.content_hash,
        is_duplicate=item.is_duplicate,
        duplicate_of_id=item.duplicate_of_id,
        entity_links=[NewsEntityLinkResponse.model_validate(link) for link in links],
    )


class NewsService:
    """Orchestrates RSS fetching, deduplication, entity linking, and warning logging."""

    def __init__(self, provider: NewsFeedProvider | None = None) -> None:
        settings = get_settings()
        self.provider: NewsFeedProvider = provider or RssFeedProvider(
            timeout_seconds=settings.NEWS_FETCH_TIMEOUT_SECONDS
        )

    async def sync_feeds(
        self,
        db: AsyncSession,
        *,
        feed_urls: list[str] | None = None,
        max_items_per_feed: int | None = None,
        similarity_threshold: float | None = None,
        now_utc: datetime | None = None,
    ) -> NewsSyncResponse:
        """Fetch configured RSS feeds, deduplicate, link entities, and persist (flushed, not committed)."""
        settings = get_settings()
        urls = feed_urls if feed_urls is not None else list(settings.NEWS_RSS_FEEDS)
        max_items = max_items_per_feed or settings.NEWS_MAX_ITEMS_PER_FEED
        threshold = similarity_threshold or settings.NEWS_DEDUP_SIMILARITY_THRESHOLD
        fetched_at = now_utc or datetime.now(UTC)

        db_stocks, _ = await stock_crud.list_filtered(
            db,
            is_active=True,
            include_non_equity=False,
            skip=0,
            limit=500,
        )
        known_symbols = {s.symbol.upper() for s in db_stocks}
        stocks: list[StockEntityLike] = list(db_stocks)
        for seed in NIFTY50_SEED:
            if seed.symbol.upper() not in known_symbols:
                stocks.append(seed)
        since_utc = fetched_at - timedelta(hours=settings.NEWS_DEFAULT_LOOKBACK_HOURS)
        candidate_titles: list[tuple[UUID, str]] = await news_crud.list_recent_titles(db, since_utc=since_utc)

        sources: list[NewsSourceSummary] = []
        warnings: list[str] = []
        feeds_succeeded = 0
        feeds_failed = 0
        total_fetched = 0
        total_inserted = 0
        total_dup_url = 0
        total_dup_fuzzy = 0
        entity_links_created = 0

        for url in urls:
            try:
                source_name, entries = await self.provider.fetch_feed(url, max_items=max_items)
                feeds_succeeded += 1
            except Exception as exc:
                feeds_failed += 1
                err_msg = f"{type(exc).__name__}: {exc}"
                warning = f"RSS feed failed ({url}): {err_msg}"
                warnings.append(warning)
                logger.warning("RSS feed fetch failed for %s: %s", url, err_msg)
                await system_event_crud.record(
                    db,
                    event_type="NEWS_FEED_FAILED",
                    severity=EventSeverity.WARNING,
                    source="news_service",
                    message=warning,
                    details_json={"feed_url": url, "error": err_msg},
                    commit=False,
                )
                sources.append(
                    NewsSourceSummary(
                        feed_url=url,
                        source_name="unknown",
                        fetched=0,
                        inserted=0,
                        duplicates_url=0,
                        duplicates_fuzzy=0,
                        error=err_msg,
                    )
                )
                continue

            inserted = 0
            dup_url = 0
            dup_fuzzy = 0

            for entry in entries:
                total_fetched += 1
                canonical = canonicalize_url(entry.article_url)
                clean_title = sanitize_text(entry.title, max_length=500)
                clean_summary = sanitize_text(entry.summary, max_length=500) or None
                if not canonical or not clean_title:
                    continue

                existing = await news_crud.get_by_url(db, canonical)
                if existing is not None:
                    dup_url += 1
                    total_dup_url += 1
                    continue

                fuzzy_match_id = find_fuzzy_duplicate(clean_title, candidate_titles, threshold=threshold)
                if fuzzy_match_id is not None:
                    dup_fuzzy += 1
                    total_dup_fuzzy += 1
                    continue

                # Keep news_items lean: skip articles that don't match any tracked/NIFTY 50 stock
                matches = link_entities(clean_title, clean_summary, stocks)
                if not matches:
                    continue

                content_hash = compute_content_hash(clean_title, canonical)
                timestamp_missing = entry.published_at is None
                published_utc = (
                    entry.published_at.astimezone(UTC)
                    if entry.published_at is not None and entry.published_at.tzinfo is not None
                    else (entry.published_at.replace(tzinfo=UTC) if entry.published_at is not None else None)
                )

                dto = NewsItemCreateDTO(
                    source_name=sanitize_text(entry.source_name, max_length=120) or source_name,
                    source_url=entry.source_url,
                    article_url=canonical,
                    title=clean_title,
                    summary=clean_summary,
                    published_at=published_utc,
                    fetched_at=fetched_at,
                    timestamp_missing=timestamp_missing,
                    content_hash=content_hash,
                    is_duplicate=False,
                    duplicate_of_id=None,
                    raw_metadata_json={},
                )
                item = await news_crud.create_item(db, dto=dto, commit=False)
                inserted += 1
                total_inserted += 1
                candidate_titles.append((item.id, clean_title))

                for match in matches:
                    await news_crud.add_entity_link(
                        db,
                        link=NewsEntityLink(
                            news_item_id=item.id,
                            symbol=match.symbol,
                            match_method=match.match_method.value,
                            confidence=match.confidence,
                        ),
                        commit=False,
                    )
                    entity_links_created += 1

            sources.append(
                NewsSourceSummary(
                    feed_url=url,
                    source_name=source_name,
                    fetched=len(entries),
                    inserted=inserted,
                    duplicates_url=dup_url,
                    duplicates_fuzzy=dup_fuzzy,
                )
            )

        completed_at = now_utc or datetime.now(UTC)
        return NewsSyncResponse(
            feeds_requested=len(urls),
            feeds_succeeded=feeds_succeeded,
            feeds_failed=feeds_failed,
            total_fetched=total_fetched,
            total_inserted=total_inserted,
            total_duplicates_url=total_dup_url,
            total_duplicates_fuzzy=total_dup_fuzzy,
            entity_links_created=entity_links_created,
            warnings=warnings,
            sources=sources,
            completed_at=completed_at,
        )
