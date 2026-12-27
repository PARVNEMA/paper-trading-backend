"""Public exports for the news domain."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.news.models import EntityMatchMethod, NewsEntityLink, NewsItem

if TYPE_CHECKING:
    from fastapi import APIRouter

__all__ = ["EntityMatchMethod", "NewsEntityLink", "NewsItem", "router"]


def __getattr__(name: str) -> APIRouter:
    """Lazily expose ``router`` to prevent circular imports when importing models."""
    if name == "router":
        from app.domains.news.router import router

        return router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
