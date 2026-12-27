"""Async CRUD repository for competitions."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.base import CRUDBase
from app.domains.competitions.models import Competition, CompetitionMode, CompetitionStatus
from app.domains.competitions.schemas import CompetitionCreate, CompetitionUpdate


class CRUDCompetition(CRUDBase[Competition, CompetitionCreate, CompetitionUpdate]):
    """Repository for competition records."""

    async def create_competition(
        self,
        db: AsyncSession,
        *,
        obj_in: CompetitionCreate,
        commit: bool = False,
    ) -> Competition:
        """Create a competition using ``flush()`` when ``commit=False``."""
        db_obj = Competition(
            name=obj_in.name,
            description=obj_in.description,
            mode=obj_in.mode.value,
            starting_capital=obj_in.starting_capital,
            cost_config_json=obj_in.cost_config_json,
            risk_config_json=obj_in.risk_config_json,
            blind_mode_enabled=obj_in.blind_mode_enabled,
            status=obj_in.status.value,
        )
        db.add(db_obj)
        if commit:
            await db.commit()
            await db.refresh(db_obj)
        else:
            await db.flush()
        return db_obj

    async def list_filtered(
        self,
        db: AsyncSession,
        *,
        mode: CompetitionMode | None = None,
        status: CompetitionStatus | None = None,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[Competition], int]:
        """Return paginated competitions filtered by mode/status."""
        stmt = select(Competition)
        count_stmt = select(func.count()).select_from(Competition)

        if mode is not None:
            stmt = stmt.where(Competition.mode == mode.value)
            count_stmt = count_stmt.where(Competition.mode == mode.value)
        if status is not None:
            stmt = stmt.where(Competition.status == status.value)
            count_stmt = count_stmt.where(Competition.status == status.value)

        stmt = stmt.order_by(Competition.created_at.desc()).offset(skip).limit(limit)
        items = list((await db.execute(stmt)).scalars().all())
        total = (await db.execute(count_stmt)).scalar_one()
        return items, total


competition_crud = CRUDCompetition(Competition)
