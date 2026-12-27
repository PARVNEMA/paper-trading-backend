"""Public exports for the analysis domain (frozen point-in-time snapshot builder)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.analysis.models import SnapshotAssetState, SnapshotNewsItem

if TYPE_CHECKING:
    from fastapi import APIRouter

__all__ = ["SnapshotAssetState", "SnapshotNewsItem", "router"]


def __getattr__(name: str) -> APIRouter:
    """Lazily expose ``router`` to prevent circular imports when importing models."""
    if name == "router":
        from app.domains.analysis.router import router

        return router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
