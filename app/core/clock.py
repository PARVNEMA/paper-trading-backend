"""Clock protocol and implementations for live and replay modes.

Provides ``Clock`` protocol along with:
- ``SystemClock`` for live mode (returns current UTC time)
- ``SimulationClock`` for deterministic historical replay mode
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class Clock(Protocol):
    """Protocol abstracting current time for testability and replay."""

    def now_utc(self) -> datetime:
        """Return the current timezone-aware UTC datetime."""
        ...

    def now_ist(self) -> datetime:
        """Return the current timezone-aware IST datetime."""
        ...

    def today_ist(self) -> date:
        """Return the current calendar date in IST."""
        ...


class SystemClock:
    """Live system clock returning real UTC/IST timestamps."""

    def now_utc(self) -> datetime:
        """Return current UTC time."""
        return datetime.now(UTC)

    def now_ist(self) -> datetime:
        """Return current IST time."""
        return self.now_utc().astimezone(IST)

    def today_ist(self) -> date:
        """Return today's date in IST."""
        return self.now_ist().date()


class SimulationClock:
    """Deterministic clock pinned to a configurable timestamp for replay mode."""

    def __init__(self, current_utc: datetime) -> None:
        if current_utc.tzinfo is None:
            raise ValueError("SimulationClock requires a timezone-aware datetime")
        self._current_utc = current_utc.astimezone(UTC)

    def advance_to(self, new_utc: datetime) -> None:
        """Move the simulation clock to a new timezone-aware UTC timestamp."""
        if new_utc.tzinfo is None:
            raise ValueError("SimulationClock requires a timezone-aware datetime")
        self._current_utc = new_utc.astimezone(UTC)

    def now_utc(self) -> datetime:
        """Return pinned UTC time."""
        return self._current_utc

    def now_ist(self) -> datetime:
        """Return pinned time converted to IST."""
        return self._current_utc.astimezone(IST)

    def today_ist(self) -> date:
        """Return pinned date in IST."""
        return self.now_ist().date()
