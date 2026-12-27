"""NSE market calendar and trading-day helpers.

All calendar checks operate on dates interpreted in IST (``Asia/Kolkata``).
DB-backed holiday overrides are passed in as ``holidays: set[date]``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
NSE_SESSION_OPEN_IST = time(hour=9, minute=15)
NSE_SESSION_CLOSE_IST = time(hour=15, minute=30)
HUMAN_DEADLINE_IST = time(hour=9, minute=0)


def to_ist(dt: datetime) -> datetime:
    """Convert a timezone-aware datetime to IST."""
    if dt.tzinfo is None:
        raise ValueError("Datetime must be timezone-aware")
    return dt.astimezone(IST)


def to_utc(dt: datetime) -> datetime:
    """Convert a timezone-aware datetime to UTC."""
    if dt.tzinfo is None:
        raise ValueError("Datetime must be timezone-aware")
    return dt.astimezone(UTC)


def is_weekend(target_date: date) -> bool:
    """Return ``True`` if ``target_date`` falls on Saturday (5) or Sunday (6)."""
    return target_date.weekday() >= 5


def is_trading_day(target_date: date, holidays: set[date] | None = None) -> bool:
    """Return ``True`` if NSE is open on ``target_date``."""
    if is_weekend(target_date):
        return False
    return not (holidays and target_date in holidays)


def next_trading_day(after_date: date, holidays: set[date] | None = None) -> date:
    """Return the first NSE trading day strictly after ``after_date``."""
    candidate = after_date + timedelta(days=1)
    while not is_trading_day(candidate, holidays=holidays):
        candidate += timedelta(days=1)
    return candidate


def previous_trading_day(before_date: date, holidays: set[date] | None = None) -> date:
    """Return the most recent NSE trading day strictly before ``before_date``."""
    candidate = before_date - timedelta(days=1)
    while not is_trading_day(candidate, holidays=holidays):
        candidate -= timedelta(days=1)
    return candidate


def get_trading_days(
    start_date: date,
    end_date: date,
    holidays: set[date] | None = None,
) -> list[date]:
    """Return all NSE trading days in ``[start_date, end_date]`` inclusive."""
    if start_date > end_date:
        return []
    days: list[date] = []
    current = start_date
    while current <= end_date:
        if is_trading_day(current, holidays=holidays):
            days.append(current)
        current += timedelta(days=1)
    return days


def human_deadline_utc(execution_date: date, hour_ist: int = 9, minute_ist: int = 0) -> datetime:
    """Return the human submission deadline (default 09:00 IST) converted to UTC."""
    deadline_ist = datetime.combine(execution_date, time(hour=hour_ist, minute=minute_ist), tzinfo=IST)
    return deadline_ist.astimezone(UTC)
