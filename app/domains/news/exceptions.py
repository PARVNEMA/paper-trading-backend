"""Domain-specific exceptions for news ingestion."""

from __future__ import annotations

from app.core.exceptions import NotFoundException


class NewsItemNotFoundException(NotFoundException):
    """Raised when a requested news article does not exist."""

    def __init__(self, news_id: str) -> None:
        super().__init__(
            detail=f"News item '{news_id}' not found",
            error_code="NEWS_ITEM_NOT_FOUND",
        )
