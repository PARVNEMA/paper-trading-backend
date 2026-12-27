"""Agents domain package (Phase 4: LLM router, scanner, LangGraph debate workflow)."""

from __future__ import annotations

from typing import Any

__all__ = ["router"]


def __getattr__(name: str) -> Any:
    """Lazy-load ``router`` to avoid circular imports during model discovery."""
    if name == "router":
        from app.domains.agents.router import router

        return router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
