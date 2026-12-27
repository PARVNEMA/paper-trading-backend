"""Business orchestration and transaction boundaries for competitions."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.competitions.crud import competition_crud
from app.domains.competitions.exceptions import CompetitionNotFoundException
from app.domains.competitions.schemas import (
    CompetitionCreate,
    CompetitionResponse,
    CompetitionUpdate,
)

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.domains.competitions.models import CompetitionMode, CompetitionStatus


class CompetitionController:
    """Controller owning transaction boundaries for competition operations."""

    async def create_competition(
        self,
        db: AsyncSession,
        *,
        payload: CompetitionCreate,
    ) -> CompetitionResponse:
        """Create a new isolated competition."""
        comp = await competition_crud.create_competition(db, obj_in=payload, commit=False)
        await db.commit()
        await db.refresh(comp)
        return CompetitionResponse.model_validate(comp)

    async def list_competitions(
        self,
        db: AsyncSession,
        *,
        mode: CompetitionMode | None = None,
        status: CompetitionStatus | None = None,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[CompetitionResponse], int]:
        """List competitions with optional mode/status filters."""
        items, total = await competition_crud.list_filtered(
            db,
            mode=mode,
            status=status,
            skip=skip,
            limit=limit,
        )
        return [CompetitionResponse.model_validate(item) for item in items], total

    async def get_competition(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID,
    ) -> CompetitionResponse:
        """Fetch a competition by ID or raise 404."""
        comp = await competition_crud.get(db, competition_id)
        if comp is None:
            raise CompetitionNotFoundException(str(competition_id))
        return CompetitionResponse.model_validate(comp)

    async def update_competition(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID,
        payload: CompetitionUpdate,
    ) -> CompetitionResponse:
        """Partially update an existing competition."""
        comp = await competition_crud.get(db, competition_id)
        if comp is None:
            raise CompetitionNotFoundException(str(competition_id))
        update_data = payload.model_dump(exclude_unset=True)
        if "status" in update_data and update_data["status"] is not None:
            update_data["status"] = update_data["status"].value
        for field, value in update_data.items():
            setattr(comp, field, value)
        db.add(comp)
        await db.commit()
        await db.refresh(comp)
        return CompetitionResponse.model_validate(comp)


competition_controller = CompetitionController()
