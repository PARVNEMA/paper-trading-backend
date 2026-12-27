"""Domain exceptions for competitions."""

from __future__ import annotations

from app.core.exceptions import NotFoundException


class CompetitionNotFoundException(NotFoundException):
    """Raised when a requested competition does not exist."""

    def __init__(self, competition_id: str) -> None:
        super().__init__(
            detail=f"Competition '{competition_id}' not found",
            error_code="COMPETITION_NOT_FOUND",
        )
