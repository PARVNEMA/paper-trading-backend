"""Domain-specific exceptions for analysis / snapshots."""

from __future__ import annotations

from app.core.exceptions import NotFoundException


class SnapshotNotFoundException(NotFoundException):
    """Raised when a requested frozen snapshot does not exist."""

    def __init__(self, snapshot_id: str) -> None:
        super().__init__(
            detail=f"Market snapshot '{snapshot_id}' not found",
            error_code="SNAPSHOT_NOT_FOUND",
        )
