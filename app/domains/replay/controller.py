"""Controller for the replay domain (owns the atomic commit boundary)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.domains.replay.service import ReplayRunner

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.domains.replay.schemas import ReplayRunRequest, ReplayRunResponse


class ReplayController:
    """Orchestrates ReplayRunner execution inside a single DB transaction."""

    async def run_replay(self, db: AsyncSession, *, req: ReplayRunRequest) -> ReplayRunResponse:
        runner = ReplayRunner()
        result = await runner.run(db, req=req)
        await db.commit()
        return result


replay_controller = ReplayController()
