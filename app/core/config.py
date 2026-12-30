"""Application configuration using Pydantic Settings.

Loads settings from environment variables and .env file with validation
and type coercion. Uses ``@lru_cache`` so the settings object is created
only once per process.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration loaded from environment / .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ── Application ──────────────────────────────────────────────────────
    APP_NAME: str = "FastAPI Template"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    ENVIRONMENT: Literal["dev", "staging", "prod"] = "dev"
    API_V1_PREFIX: str = "/api/v1"

    # ── Database ─────────────────────────────────────────────────────────
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/app"
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_ECHO: bool = False

    # ── Authentication / JWT ─────────────────────────────────────────────
    SECRET_KEY: str = "CHANGE-ME-IN-PRODUCTION"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # ── CORS ─────────────────────────────────────────────────────────────
    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:8000"]

    # ── Redis ────────────────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379/0"

    # ── Trusted Hosts ────────────────────────────────────────────────────
    TRUSTED_HOSTS: list[str] = ["localhost", "127.0.0.1"]

    # ── First Superuser (seed) ───────────────────────────────────────────
    FIRST_SUPERUSER_EMAIL: str = "admin@example.com"
    FIRST_SUPERUSER_PASSWORD: str = "changethis"

    # ── Trading & Market Data (Phase 1) ──────────────────────────────────
    MARKET_DATA_PROVIDER: str = "yfinance"
    MARKET_TIMEZONE: str = "Asia/Kolkata"
    BENCHMARK_SYMBOL: str = "NIFTYBEES.NS"
    CONTEXT_INDEX_SYMBOL: str = "^NSEI"
    DEFAULT_UNIVERSE_VERSION: str = "nifty50-v1"
    YFINANCE_BATCH_SIZE: int = 12
    YFINANCE_MAX_RETRIES: int = 3
    YFINANCE_BASE_BACKOFF_SECONDS: float = 2.0
    YFINANCE_CIRCUIT_BREAKER_THRESHOLD: int = 3
    PRICE_JUMP_ANOMALY_PCT: float = 20.0
    DEFAULT_STARTING_CAPITAL: float = 100000.0
    DEFAULT_SLIPPAGE_PCT: float = 0.001
    DEFAULT_FLAT_FEE: float = 20.0
    HUMAN_DEADLINE_HOUR_IST: int = 9
    HUMAN_DEADLINE_MINUTE_IST: int = 0
    AI_PAUSED: bool = False

    # ── Web Search Tool for AI (Trusted Stock News Domains) ──────────────
    WEB_SEARCH_ENABLED: bool = True
    WEB_SEARCH_TIMEOUT_SECONDS: float = 20.0
    WEB_SEARCH_MAX_RESULTS: int = 3
    TRUSTED_NEWS_DOMAINS: list[str] = [
        "economictimes.indiatimes.com",
        "moneycontrol.com",
        "livemint.com",
        "business-standard.com",
        "reuters.com",
        "cnbctv18.com",
        "ndtvprofit.com",
        "nseindia.com",
    ]

    # ── LLM Router & Agents (Phase 4) ────────────────────────────────────
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GEMINI_DECISION_MODEL: str = "gemini-decision-2"
    GEMINI_DECISION_API_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta"
    GEMINI_DECISION_TIMEOUT_SECONDS: float = 15.0
    DECISION_MAX_RED_FLAG_PROB: float = 0.35
    DECISION_MAX_VIOLATION_PROB: float = 0.35
    DECISION_MIN_TREND_ALIGNED_PROB: float = 0.50
    DECISION_MIN_VERDICT_CONFIDENCE: float = 0.55
    DECISION_MAX_INSUFFICIENT_DATA_PROB: float = 0.35
    DECISION_MIN_SETUP_QUALITY_SCORE: float = 2.5
    DECISION_MIN_RISK_REWARD_SCORE: float = 1.5
    DECISION_MIN_NEWS_SENTIMENT_SCORE: float = 2.0
    DECISION_DEFAULT_STOP_LOSS_PCT: float = 0.03
    DECISION_DEFAULT_TARGET_PCT: float = 0.06
    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "llama-3.3-70b-versatile"
    OLLAMA_BASE_URL: str = ""
    OLLAMA_MODEL: str = "llama3.1:8b"
    LLM_TIMEOUT_SECONDS: float = 30.0
    MAX_LLM_CALLS_PER_RUN: int = 24
    MAX_LLM_TOKENS_PER_RUN: int = 60000
    SCANNER_MAX_CANDIDATES: int = 6
    LLM_CACHE_ENABLED: bool = True

    # ── LangSmith Observability ──────────────────────────────────────────
    LANGSMITH_TRACING: bool = False
    LANGSMITH_API_KEY: str = ""
    LANGSMITH_PROJECT: str = "agentic-trading"
    LANGSMITH_ENDPOINT: str = "https://api.smith.langchain.com"

    # ── Scheduler & Analytics (Phase 5) ──────────────────────────────────
    SCHEDULER_ENABLED: bool = False
    SCHEDULER_MORNING_HOUR_IST: int = 8
    SCHEDULER_MORNING_MINUTE_IST: int = 30
    SCHEDULER_EVENING_HOUR_IST: int = 16
    SCHEDULER_EVENING_MINUTE_IST: int = 15
    ANALYTICS_MIN_SAMPLE_SIZE: int = 20

    # ── Validators ───────────────────────────────────────────────────────
    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def validate_database_url(cls, v: str) -> str:
        """Ensure the database URL uses an async driver."""
        if v and not v.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must use the asyncpg driver " "(postgresql+asyncpg://...)")
        return v


@lru_cache
def get_settings() -> Settings:
    """Return a cached ``Settings`` instance.

    The ``@lru_cache`` decorator guarantees the ``.env`` file is read and
    the object is constructed only once per process lifetime.
    """
    return Settings()
