"""Framework-agnostic ``SnapshotBuilder`` producing immutable SHA-256 hashed snapshots."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.core.config import get_settings
from app.domains.analysis.crud import snapshot_crud
from app.domains.analysis.models import SnapshotAssetState
from app.domains.analysis.schemas import (
    SnapshotAssetStateResponse,
    SnapshotDetailResponse,
)
from app.domains.competitions.crud import competition_crud
from app.domains.competitions.exceptions import CompetitionNotFoundException
from app.domains.market_data.crud import stock_crud
from app.domains.market_data.indicators import calculate_indicators
from app.domains.market_data.models import DataStatus, MarketSnapshot
from app.domains.market_data.universe import all_seed_stocks

if TYPE_CHECKING:
    from datetime import date
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


def compute_snapshot_hash(
    *,
    universe_version: str,
    trade_date: date,
    cutoff_utc: datetime,
    assets_payload: list[dict[str, Any]],
) -> str:
    """Compute a deterministic SHA-256 digest over frozen market state."""
    canonical = {
        "universe_version": universe_version,
        "trade_date": trade_date.isoformat(),
        "cutoff_utc": cutoff_utc.astimezone(UTC).isoformat(),
        "assets": sorted(assets_payload, key=lambda a: str(a["symbol"])),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class SnapshotBuilder:
    """Builds or returns existing immutable point-in-time snapshots."""

    async def build_snapshot(
        self,
        db: AsyncSession,
        *,
        competition_id: UUID,
        trade_date: date,
        cutoff_utc: datetime,
        symbols: list[str] | None = None,
        candle_limit: int = 300,
    ) -> SnapshotDetailResponse:
        """Freeze candles + indicators at ``cutoff_utc`` (flushed, not committed).

        If a snapshot already exists for ``(competition_id, trade_date, cutoff_utc)``,
        returns that immutable snapshot without overwriting it.
        """
        comp = await competition_crud.get(db, competition_id)
        if comp is None:
            raise CompetitionNotFoundException(str(competition_id))

        normalized_cutoff = cutoff_utc.astimezone(UTC) if cutoff_utc.tzinfo else cutoff_utc.replace(tzinfo=UTC)

        existing = await snapshot_crud.get_by_key(
            db,
            competition_id=competition_id,
            trade_date=trade_date,
            cutoff_utc=normalized_cutoff,
        )
        if existing is not None:
            return await self.get_snapshot_detail(db, snapshot=existing)

        settings = get_settings()
        universe_version = settings.DEFAULT_UNIVERSE_VERSION

        if symbols:
            target_symbols = sorted({s.strip().upper() for s in symbols if s.strip()})
        else:
            active_stocks, _ = await stock_crud.list_filtered(
                db,
                is_active=True,
                include_non_equity=True,
                skip=0,
                limit=500,
            )
            catalog_symbols = {s.symbol.upper() for s in all_seed_stocks()}
            db_symbols = {s.symbol.upper() for s in active_stocks}
            target_symbols = sorted(catalog_symbols | db_symbols)

        warnings: list[str] = []
        assets_to_persist: list[SnapshotAssetState] = []
        hash_assets_payload: list[dict[str, Any]] = []
        fresh_count = 0
        pending_count = 0

        for sym in target_symbols:
            candles = await snapshot_crud.get_candles_as_of(
                db,
                symbol=sym,
                trade_date=trade_date,
                cutoff_utc=normalized_cutoff,
                limit=candle_limit,
            )
            if not candles:
                pending_count += 1
                warnings.append(f"{sym}: no valid candles as of {trade_date.isoformat()}")
                ind_json: dict[str, Any] = {}
                as_of_date = None
                close_price = None
                asset_status = DataStatus.PENDING_DATA.value
            else:
                fresh_count += 1
                ind = calculate_indicators(sym, candles)
                ind_json = ind.model_dump(mode="json")
                as_of_date = ind.as_of_date
                close_price = ind.close_price
                asset_status = DataStatus.FRESH.value
                if as_of_date is not None and as_of_date < trade_date:
                    asset_status = DataStatus.STALE.value
                    warnings.append(
                        f"{sym}: latest candle {as_of_date.isoformat()} older than {trade_date.isoformat()}"
                    )

            assets_to_persist.append(
                SnapshotAssetState(
                    symbol=sym,
                    as_of_date=as_of_date,
                    close_price=close_price,
                    data_status=asset_status,
                    indicators_json=ind_json,
                )
            )
            hash_assets_payload.append(
                {
                    "symbol": sym,
                    "as_of_date": as_of_date.isoformat() if as_of_date else None,
                    "close_price": str(close_price) if close_price is not None else None,
                    "data_status": asset_status,
                }
            )

        if not target_symbols or fresh_count == 0:
            overall_status = DataStatus.PENDING_DATA.value
        elif pending_count > 0:
            overall_status = DataStatus.STALE.value
        else:
            overall_status = DataStatus.FRESH.value

        snapshot_hash = compute_snapshot_hash(
            universe_version=universe_version,
            trade_date=trade_date,
            cutoff_utc=normalized_cutoff,
            assets_payload=hash_assets_payload,
        )

        snapshot = MarketSnapshot(
            competition_id=competition_id,
            trade_date=trade_date,
            cutoff_utc=normalized_cutoff,
            snapshot_hash=snapshot_hash,
            universe_version=universe_version,
            data_status=overall_status,
            symbols_count=len(target_symbols),
            data_warnings_json=warnings,
        )
        db.add(snapshot)
        await db.flush()

        for asset in assets_to_persist:
            asset.snapshot_id = snapshot.id
            db.add(asset)

        await db.flush()
        return await self.get_snapshot_detail(db, snapshot=snapshot)

    async def get_snapshot_detail(
        self,
        db: AsyncSession,
        *,
        snapshot: MarketSnapshot,
    ) -> SnapshotDetailResponse:
        assets = await snapshot_crud.get_assets(db, snapshot.id)
        return SnapshotDetailResponse(
            id=snapshot.id,
            competition_id=snapshot.competition_id,
            trade_date=snapshot.trade_date,
            cutoff_utc=snapshot.cutoff_utc,
            snapshot_hash=snapshot.snapshot_hash,
            universe_version=snapshot.universe_version,
            data_status=snapshot.data_status,
            symbols_count=snapshot.symbols_count,
            data_warnings_json=snapshot.data_warnings_json,
            created_at=snapshot.created_at,
            assets=[SnapshotAssetStateResponse.model_validate(a) for a in assets],
        )


snapshot_builder = SnapshotBuilder()
