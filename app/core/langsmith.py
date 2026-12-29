"""LangSmith tracing configuration helper.

Reads settings via ``get_settings()`` and exports the standard LangSmith
environment variables at startup so LangGraph and ``@traceable`` spans
report to the configured project automatically.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING

from app.core.config import get_settings

if TYPE_CHECKING:
    from app.core.config import Settings

logger = logging.getLogger(__name__)


def ensure_langsmith_pydantic_rebuild() -> None:
    """Resolve ``RunTree`` forward refs for Pydantic 2.9 + LangSmith compatibility."""
    try:
        from langsmith.run_trees import RunTree

        RunTree.model_rebuild(_types_namespace={"Path": Path})
    except Exception:
        logger.debug("Skipping LangSmith RunTree.model_rebuild()", exc_info=True)


def configure_langsmith(settings: Settings | None = None) -> bool:
    """Configure LangSmith tracing environment variables.

    Returns ``True`` when tracing is active (enabled and API key present),
    otherwise ``False``. Never logs the API key.
    """
    cfg = settings or get_settings()
    ensure_langsmith_pydantic_rebuild()

    if not cfg.LANGSMITH_TRACING:
        os.environ["LANGSMITH_TRACING"] = "false"
        return False

    if not cfg.LANGSMITH_API_KEY.strip():
        os.environ["LANGSMITH_TRACING"] = "false"
        logger.warning("LANGSMITH_TRACING is true but LANGSMITH_API_KEY is empty; tracing disabled")
        return False

    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_API_KEY"] = cfg.LANGSMITH_API_KEY.strip()
    os.environ["LANGSMITH_PROJECT"] = cfg.LANGSMITH_PROJECT.strip() or "agentic-trading"
    os.environ["LANGSMITH_ENDPOINT"] = cfg.LANGSMITH_ENDPOINT.strip() or "https://api.smith.langchain.com"
    logger.info("LangSmith tracing enabled for project=%s", os.environ["LANGSMITH_PROJECT"])
    return True
