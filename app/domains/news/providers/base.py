"""Provider protocol and DTOs for news feed adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from datetime import datetime


@dataclass(frozen=True, slots=True)
class RawFeedEntry:
    """Normalized entry returned by a ``NewsFeedProvider``."""

    source_name: str
    source_url: str
    article_url: str
    title: str
    summary: str | None
    published_at: datetime | None
    raw_metadata: dict[str, Any] = field(default_factory=dict)


class NewsFeedProvider(Protocol):
    """Adapter interface for fetching RSS/news entries."""

    async def fetch_feed(self, feed_url: str, *, max_items: int = 30) -> tuple[str, list[RawFeedEntry]]:
        """Fetch entries from ``feed_url``.

        Returns ``(source_name, entries)``. Raises on HTTP/network errors so callers
        can degrade explicitly and record a system event.
        """
        ...
