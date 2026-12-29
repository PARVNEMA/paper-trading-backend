"""Unit tests for LangSmith startup configuration helper."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from app.core.config import Settings
from app.core.langsmith import configure_langsmith

if TYPE_CHECKING:
    import pytest


def test_configure_langsmith_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    cfg = Settings(
        DATABASE_URL="postgresql+asyncpg://u:p@localhost:5432/db",
        LANGSMITH_TRACING=False,
        LANGSMITH_API_KEY="lsv2_test_key",
    )
    assert configure_langsmith(cfg) is False
    assert os.environ["LANGSMITH_TRACING"] == "false"


def test_configure_langsmith_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    cfg = Settings(
        DATABASE_URL="postgresql+asyncpg://u:p@localhost:5432/db",
        LANGSMITH_TRACING=True,
        LANGSMITH_API_KEY="",
    )
    assert configure_langsmith(cfg) is False
    assert os.environ["LANGSMITH_TRACING"] == "false"


def test_configure_langsmith_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "LANGSMITH_ENDPOINT"):
        monkeypatch.delenv(var, raising=False)
    cfg = Settings(
        DATABASE_URL="postgresql+asyncpg://u:p@localhost:5432/db",
        LANGSMITH_TRACING=True,
        LANGSMITH_API_KEY="lsv2_test_key",
        LANGSMITH_PROJECT="my-trading-proj",
        LANGSMITH_ENDPOINT="https://api.smith.langchain.com",
    )
    assert configure_langsmith(cfg) is True
    assert os.environ["LANGSMITH_TRACING"] == "true"
    assert os.environ["LANGSMITH_API_KEY"] == "lsv2_test_key"
    assert os.environ["LANGSMITH_PROJECT"] == "my-trading-proj"
    assert os.environ["LANGSMITH_ENDPOINT"] == "https://api.smith.langchain.com"
