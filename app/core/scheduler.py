"""APScheduler integration with PostgreSQL advisory locks for IST trading jobs (Phase 5)."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import text

from app.core.config import get_settings
from app.db.session import _get_session_factory
from app.domains.market_data.service import MarketDataService
from app.domains.news.crud import news_crud
from app.domains.news.service import NewsService
from app.domains.system_events.crud import system_event_crud
from app.domains.system_events.models import EventSeverity

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

MORNING_LOCK_KEY = 910001
EVENING_LOCK_KEY = 910002

# Fallback in-process lock set when running on non-PostgreSQL dialects (e.g. SQLite tests).
_LOCAL_LOCKS: set[int] = set()
_scheduler: AsyncIOScheduler | None = None


async def try_acquire_advisory_lock(db: AsyncSession, lock_key: int) -> bool:
    """Attempt to acquire a non-blocking PostgreSQL advisory lock (or local fallback)."""
    bind = db.get_bind()
    dialect_name = bind.dialect.name if bind is not None else ""
    if dialect_name == "postgresql":
        result = await db.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_key})
        return bool(result.scalar())
    if lock_key in _LOCAL_LOCKS:
        return False
    _LOCAL_LOCKS.add(lock_key)
    return True


async def release_advisory_lock(db: AsyncSession, lock_key: int) -> None:
    """Release a previously acquired advisory lock."""
    bind = db.get_bind()
    dialect_name = bind.dialect.name if bind is not None else ""
    if dialect_name == "postgresql":
        await db.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})
        return
    _LOCAL_LOCKS.discard(lock_key)


@asynccontextmanager
async def advisory_lock(db: AsyncSession, lock_key: int) -> AsyncIterator[bool]:
    """Async context manager yielding ``True`` if this worker holds the lock."""
    acquired = await try_acquire_advisory_lock(db, lock_key)
    try:
        yield acquired
    finally:
        if acquired:
            await release_advisory_lock(db, lock_key)


async def run_morning_job() -> bool:
    """Morning IST job (default 08:30 IST): sync RSS news under advisory lock."""
    session_factory = _get_session_factory()
    async with session_factory() as db, advisory_lock(db, MORNING_LOCK_KEY) as acquired:
        if not acquired:
            logger.info("Skipping morning job — advisory lock %d already held", MORNING_LOCK_KEY)
            return False
        try:
            summary = await NewsService().sync_feeds(db)
            total_dups = summary.total_duplicates_url + summary.total_duplicates_fuzzy
            await system_event_crud.record(
                db,
                event_type="SCHEDULER_MORNING_RUN",
                severity=EventSeverity.INFO,
                source="scheduler",
                message=f"Morning news sync complete: {summary.total_inserted} new item(s)",
                details_json={"inserted": summary.total_inserted, "duplicates": total_dups},
            )
            await db.commit()
            return True
        except Exception as exc:
            await db.rollback()
            logger.exception("Morning scheduled job failed: %s", exc)
            return False


async def run_evening_job(*, news_retention_days: int = 30) -> bool:
    """Evening IST job (default 16:15 IST): sync tracked stocks EOD and prune old unpinned news."""
    session_factory = _get_session_factory()
    async with session_factory() as db, advisory_lock(db, EVENING_LOCK_KEY) as acquired:
        if not acquired:
            logger.info("Skipping evening job — advisory lock %d already held", EVENING_LOCK_KEY)
            return False
        try:
            sync_summary = await MarketDataService().sync_daily_candles(db, lookback_days=5)
            cutoff_utc = datetime.now(UTC) - timedelta(days=news_retention_days)
            pruned_news = await news_crud.delete_unpinned_older_than(db, cutoff_utc=cutoff_utc)
            await system_event_crud.record(
                db,
                event_type="SCHEDULER_EVENING_RUN",
                severity=EventSeverity.INFO,
                source="scheduler",
                message=(
                    f"Evening EOD sync complete: {sync_summary.synced_symbols}/{sync_summary.requested_symbols} "
                    f"tracked stock(s), {pruned_news} old news item(s) pruned"
                ),
                details_json={
                    "synced_symbols": sync_summary.synced_symbols,
                    "requested_symbols": sync_summary.requested_symbols,
                    "failed_symbols": sync_summary.failed_symbols,
                    "candles_upserted": sync_summary.candles_upserted,
                    "pruned_news": pruned_news,
                },
            )
            await db.commit()
            return True
        except Exception as exc:
            await db.rollback()
            logger.exception("Evening scheduled job failed: %s", exc)
            return False


def create_scheduler() -> AsyncIOScheduler:
    """Build an ``AsyncIOScheduler`` configured with morning and evening IST cron jobs."""
    settings = get_settings()
    tz = ZoneInfo(settings.MARKET_TIMEZONE)
    scheduler = AsyncIOScheduler(timezone=tz)

    scheduler.add_job(
        run_morning_job,
        trigger=CronTrigger(
            day_of_week="mon-fri",
            hour=settings.SCHEDULER_MORNING_HOUR_IST,
            minute=settings.SCHEDULER_MORNING_MINUTE_IST,
            timezone=tz,
        ),
        id="morning_ist_job",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )
    scheduler.add_job(
        run_evening_job,
        trigger=CronTrigger(
            day_of_week="mon-fri",
            hour=settings.SCHEDULER_EVENING_HOUR_IST,
            minute=settings.SCHEDULER_EVENING_MINUTE_IST,
            timezone=tz,
        ),
        id="evening_ist_job",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )
    return scheduler


def start_scheduler() -> AsyncIOScheduler | None:
    """Start the global scheduler when ``SCHEDULER_ENABLED=True``."""
    global _scheduler
    settings = get_settings()
    if not settings.SCHEDULER_ENABLED:
        logger.info("Scheduler disabled (SCHEDULER_ENABLED=False)")
        return None
    if _scheduler is None:
        _scheduler = create_scheduler()
    if not _scheduler.running:
        _scheduler.start()
        logger.info(
            "Scheduler started (%s): morning=%02d:%02d evening=%02d:%02d",
            settings.MARKET_TIMEZONE,
            settings.SCHEDULER_MORNING_HOUR_IST,
            settings.SCHEDULER_MORNING_MINUTE_IST,
            settings.SCHEDULER_EVENING_HOUR_IST,
            settings.SCHEDULER_EVENING_MINUTE_IST,
        )
    return _scheduler


def stop_scheduler() -> None:
    """Stop the global scheduler gracefully if running."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")
    _scheduler = None


def is_scheduler_running() -> bool:
    """Return whether the global APScheduler instance is currently running."""
    return _scheduler is not None and _scheduler.running
