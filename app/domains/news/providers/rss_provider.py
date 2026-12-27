"""Async RSS feed provider using ``httpx`` and ``feedparser``."""

from __future__ import annotations

import asyncio
import calendar
import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import feedparser
import httpx

from app.domains.news.dedup import sanitize_text
from app.domains.news.providers.base import RawFeedEntry

logger = logging.getLogger(__name__)


def _parse_entry_datetime(entry: Any) -> datetime | None:
    """Convert feedparser ``struct_time`` fields into timezone-aware UTC ``datetime``.

    Returns ``None`` when the feed omits a parseable timestamp (never fabricates one).
    """
    for field_name in ("published_parsed", "updated_parsed"):
        parsed_tuple = entry.get(field_name)
        if parsed_tuple is not None:
            try:
                epoch = calendar.timegm(parsed_tuple)
                return datetime.fromtimestamp(epoch, tz=UTC)
            except (TypeError, ValueError, OverflowError):
                continue
    return None


def _derive_source_name(parsed_feed: Any, feed_url: str) -> str:
    feed_meta = parsed_feed.get("feed", {}) if hasattr(parsed_feed, "get") else {}
    raw_title = feed_meta.get("title") if hasattr(feed_meta, "get") else None
    cleaned = sanitize_text(str(raw_title) if raw_title else None, max_length=120)
    if cleaned:
        return cleaned
    return urlsplit(feed_url).netloc or "unknown_rss"


def _parse_feed_xml(xml_text: str, feed_url: str, max_items: int) -> tuple[str, list[RawFeedEntry]]:
    parsed = feedparser.parse(xml_text)
    source_name = _derive_source_name(parsed, feed_url)
    entries: list[RawFeedEntry] = []
    for raw_entry in list(parsed.entries)[:max_items]:
        link = str(raw_entry.get("link") or "").strip()
        title = sanitize_text(str(raw_entry.get("title") or ""), max_length=500)
        if not link or not title:
            continue
        raw_summary = raw_entry.get("summary") or raw_entry.get("description")
        summary = sanitize_text(str(raw_summary) if raw_summary else None, max_length=2000) or None
        published_at = _parse_entry_datetime(raw_entry)
        entry_source = raw_entry.get("source")
        entry_source_name = source_name
        if isinstance(entry_source, dict) and entry_source.get("title"):
            entry_source_name = sanitize_text(str(entry_source["title"]), max_length=120) or source_name

        entries.append(
            RawFeedEntry(
                source_name=entry_source_name,
                source_url=feed_url,
                article_url=link,
                title=title,
                summary=summary,
                published_at=published_at,
                raw_metadata={
                    "feed_id": str(raw_entry.get("id") or ""),
                    "author": sanitize_text(str(raw_entry.get("author") or ""), max_length=120) or None,
                },
            )
        )
    return source_name, entries


class RssFeedProvider:
    """Fetches RSS feeds asynchronously with strict HTTP timeout."""

    def __init__(self, *, timeout_seconds: float = 10.0) -> None:
        self.timeout_seconds = timeout_seconds

    async def fetch_feed(self, feed_url: str, *, max_items: int = 30) -> tuple[str, list[RawFeedEntry]]:
        """Download RSS XML with ``httpx`` and parse off the event loop via ``asyncio.to_thread``."""
        headers = {"User-Agent": "AgenticPaperTradingBot/1.0 (+free-rss-reader)"}
        async with httpx.AsyncClient(timeout=self.timeout_seconds, follow_redirects=True) as client:
            response = await client.get(feed_url, headers=headers)
            response.raise_for_status()
            xml_text = response.text
        logger.debug("Fetched RSS feed %s (%d bytes)", feed_url, len(xml_text))
        return await asyncio.to_thread(_parse_feed_xml, xml_text, feed_url, max_items)
