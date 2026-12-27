"""Trading domain package.

Lazily exposes ``router`` via PEP 562 ``__getattr__`` so importing
``app.domains.trading.models`` from ``app/models/__init__.py`` never
triggers circular router imports.
"""

from __future__ import annotations

from typing import Any

__all__ = ["router"]


def __getattr__(name: str) -> Any:
    if name == "router":
        from app.domains.trading.router import router

        return router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
