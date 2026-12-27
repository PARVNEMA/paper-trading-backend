"""Unit tests for Clock implementations and NSE market calendar helpers."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.core.clock import SimulationClock, SystemClock
from app.core.market_calendar import (
    get_trading_days,
    human_deadline_utc,
    is_trading_day,
    is_weekend,
    next_trading_day,
    previous_trading_day,
    to_ist,
    to_utc,
)


def test_system_clock_returns_aware_datetimes() -> None:
    clock = SystemClock()
    now_utc = clock.now_utc()
    now_ist = clock.now_ist()
    assert now_utc.tzinfo is not None
    assert now_ist.tzinfo is not None
    assert clock.today_ist() == now_ist.date()


def test_simulation_clock_pins_and_advances() -> None:
    start = datetime(2026, 12, 24, 3, 30, tzinfo=UTC)
    clock = SimulationClock(start)
    assert clock.now_utc() == start
    assert clock.now_ist().hour == 9
    assert clock.now_ist().minute == 0
    assert clock.today_ist() == date(2026, 12, 24)

    nxt = datetime(2026, 12, 28, 12, 30, tzinfo=UTC)
    clock.advance_to(nxt)
    assert clock.now_utc() == nxt
    assert clock.today_ist() == date(2026, 12, 28)


def test_simulation_clock_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        SimulationClock(datetime(2026, 12, 24, 9, 0))


def test_calendar_timezone_and_trading_days() -> None:
    dt_utc = datetime(2026, 12, 24, 3, 30, tzinfo=UTC)
    dt_ist = to_ist(dt_utc)
    assert dt_ist.hour == 9
    assert dt_ist.minute == 0
    assert to_utc(dt_ist) == dt_utc

    with pytest.raises(ValueError, match="timezone-aware"):
        to_ist(datetime(2026, 12, 24, 9, 0))
    with pytest.raises(ValueError, match="timezone-aware"):
        to_utc(datetime(2026, 12, 24, 9, 0))

    holidays = {date(2026, 12, 25)}
    assert is_weekend(date(2026, 12, 26)) is True  # Saturday
    assert is_trading_day(date(2026, 12, 24), holidays) is True  # Thursday
    assert is_trading_day(date(2026, 12, 25), holidays) is False  # Holiday (Friday)
    assert next_trading_day(date(2026, 12, 24), holidays) == date(2026, 12, 28)
    assert previous_trading_day(date(2026, 12, 28), holidays) == date(2026, 12, 24)
    assert get_trading_days(date(2026, 12, 24), date(2026, 12, 28), holidays) == [
        date(2026, 12, 24),
        date(2026, 12, 28),
    ]
    assert get_trading_days(date(2026, 12, 28), date(2026, 12, 24), holidays) == []

    deadline = human_deadline_utc(date(2026, 12, 24))
    assert deadline == datetime(2026, 12, 24, 3, 30, tzinfo=UTC)
