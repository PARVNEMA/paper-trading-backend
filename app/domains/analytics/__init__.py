"""Analytics domain package (Phase 5: Sharpe/Sortino/drawdown/alpha/calibration)."""

from __future__ import annotations

from typing import Any

__all__ = ["router"]


def __getattr__(name: str) -> Any:
    """Lazy-load ``router`` to avoid circular imports during model discovery."""
    if name == "router":
        from app.domains.analytics.router import router

        return router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
