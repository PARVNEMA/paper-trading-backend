"""Public exports for the market_data domain."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.market_data.models import (
    DataStatus,
    MarketCalendarDay,
    MarketCandle,
    MarketSnapshot,
    Stock,
    UniverseConstituent,
)

if TYPE_CHECKING:
    from fastapi import APIRouter

__all__ = [
    "DataStatus",
    "MarketCalendarDay",
    "MarketCandle",
    "MarketSnapshot",
    "Stock",
    "UniverseConstituent",
    "router",
]


def __getattr__(name: str) -> APIRouter:
    """Lazily expose ``router`` to prevent circular imports when importing models."""
    if name == "router":
        from app.domains.market_data.router import router

        return router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
