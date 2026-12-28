"""Integration tests for frozen point-in-time market snapshots."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from app.domains.analysis.controller import analysis_controller
from app.domains.analysis.schemas import SnapshotCreateRequest
from app.domains.analysis.service import SnapshotBuilder
from app.domains.competitions.crud import competition_crud
from app.domains.competitions.models import CompetitionMode, CompetitionStatus
from app.domains.competitions.schemas import CompetitionCreate
from app.domains.market_data.models import MarketCandle, Stock

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_frozen_snapshot_point_in_time_and_immutability(db_session: AsyncSession) -> None:
    comp = await competition_crud.create_competition(
        db_session,
        obj_in=CompetitionCreate(
            name="Snapshot Test Comp",
            mode=CompetitionMode.LIVE,
            starting_capital=Decimal("100000.00"),
            status=CompetitionStatus.ACTIVE,
        ),
        commit=False,
    )
    db_session.add(
        Stock(
            symbol="TCS.NS",
            company_name="Tata Consultancy Services",
            aliases_json=[],
            is_active=True,
        )
    )
    cutoff = datetime(2026, 12, 24, 3, 30, tzinfo=UTC)
    trade_day = date(2026, 12, 23)

    # Seed 30 candles fetched BEFORE cutoff
    for i in range(30):
        d = date(2026, 11, 20) + timedelta(days=i)
        base = Decimal("4000") + Decimal(i * 5)
        db_session.add(
            MarketCandle(
                provider="yfinance",
                symbol="TCS.NS",
                interval="1d",
                candle_date=d,
                open_price=base,
                high_price=base + Decimal("20"),
                low_price=base - Decimal("10"),
                close_price=base + Decimal("10"),
                adj_close=base + Decimal("10"),
                volume=100_000,
                is_valid=True,
                fetched_at=cutoff - timedelta(hours=1),
            )
        )

    # Seed one candle fetched AFTER cutoff (must NOT leak into snapshot!)
    db_session.add(
        MarketCandle(
            provider="yfinance",
            symbol="TCS.NS",
            interval="1d",
            candle_date=trade_day,
            open_price=Decimal("9999"),
            high_price=Decimal("9999"),
            low_price=Decimal("9999"),
            close_price=Decimal("9999"),
            adj_close=Decimal("9999"),
            volume=999_999,
            is_valid=True,
            fetched_at=cutoff + timedelta(hours=2),
        )
    )
    await db_session.commit()

    builder = SnapshotBuilder()
    snap1 = await builder.build_snapshot(
        db_session,
        competition_id=comp.id,
        trade_date=trade_day,
        cutoff_utc=cutoff,
        symbols=["TCS.NS"],
    )
    await db_session.commit()

    assert len(snap1.snapshot_hash) == 64
    assert snap1.symbols_count == 1
    assert snap1.assets[0].close_price != Decimal("9999.0000")

    # Re-requesting the same (competition_id, trade_date, cutoff_utc) returns the EXACT SAME immutable snapshot
    snap2 = await analysis_controller.create_snapshot(
        db_session,
        payload=SnapshotCreateRequest(
            competition_id=comp.id,
            trade_date=trade_day,
            cutoff_utc=cutoff,
            symbols=["TCS.NS"],
        ),
    )
    assert snap2.id == snap1.id
    assert snap2.snapshot_hash == snap1.snapshot_hash
