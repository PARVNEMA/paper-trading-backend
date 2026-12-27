"""Public exports for the competitions domain."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.competitions.models import Competition, CompetitionMode, CompetitionStatus

if TYPE_CHECKING:
    from fastapi import APIRouter

__all__ = ["Competition", "CompetitionMode", "CompetitionStatus", "router"]


def __getattr__(name: str) -> APIRouter:
    """Lazily expose ``router`` to prevent circular imports when importing models."""
    if name == "router":
        from app.domains.competitions.router import router

        return router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
