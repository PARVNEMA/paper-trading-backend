"""Unit tests for analytics calculators (Sharpe, Sortino, drawdown, calibration) and advisory lock."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from app.core.scheduler import advisory_lock, create_scheduler
from app.domains.analytics.calculators import (
    compute_calibration_buckets,
    compute_equity_metrics,
    compute_trade_stats,
)
from app.domains.trading.models import PortfolioSnapshot, Trade

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def _make_snap(idx: int, equity: str, daily_ret_pct: str) -> PortfolioSnapshot:
    return PortfolioSnapshot(
        portfolio_id=uuid.uuid4(),
        snapshot_date=date(2026, 11, 1) + timedelta(days=idx),
        cash_balance=Decimal(equity),
        positions_value=Decimal("0.00"),
        total_equity=Decimal(equity),
        daily_return_pct=Decimal(daily_ret_pct),
    )


def test_compute_equity_metrics_with_low_sample_warning() -> None:
    snaps = [
        _make_snap(0, "101000.00", "1.0000"),
        _make_snap(1, "99990.00", "-1.0000"),
        _make_snap(2, "102000.00", "2.0102"),
        _make_snap(3, "104000.00", "1.9608"),
    ]
    metrics = compute_equity_metrics(
        snaps,
        starting_capital=Decimal("100000.00"),
        benchmark_return_pct=Decimal("1.5000"),
        min_sample_size=20,
    )
    assert metrics["sample_size"] == 4
    assert metrics["low_sample_warning"] is True
    assert metrics["total_return_pct"] == Decimal("4.0000")
    assert metrics["alpha_vs_benchmark_pct"] == Decimal("2.5000")
    assert metrics["max_drawdown_pct"] is not None
    assert Decimal(str(metrics["max_drawdown_pct"])) > Decimal("0")
    assert metrics["sharpe_ratio"] is not None
    assert metrics["sortino_ratio"] is not None


def test_compute_trade_stats_empty_and_populated() -> None:
    empty = compute_trade_stats([])
    assert empty["total_trades"] == 0
    assert empty["win_rate_pct"] is None

    trades = [
        Trade(
            portfolio_id=uuid.uuid4(),
            symbol="TCS.NS",
            quantity=10,
            entry_date=date(2026, 11, 1),
            exit_date=date(2026, 11, 5),
            entry_price=Decimal("4000"),
            exit_price=Decimal("4100"),
            gross_pnl=Decimal("1000"),
            total_charges=Decimal("40"),
            net_pnl=Decimal("960"),
            exit_reason="TARGET",
        ),
        Trade(
            portfolio_id=uuid.uuid4(),
            symbol="INFY.NS",
            quantity=10,
            entry_date=date(2026, 11, 2),
            exit_date=date(2026, 11, 6),
            entry_price=Decimal("1800"),
            exit_price=Decimal("1750"),
            gross_pnl=Decimal("-500"),
            total_charges=Decimal("40"),
            net_pnl=Decimal("-540"),
            exit_reason="STOP_LOSS",
        ),
    ]
    stats = compute_trade_stats(trades)
    assert stats["total_trades"] == 2
    assert stats["win_count"] == 1
    assert stats["loss_count"] == 1
    assert stats["win_rate_pct"] == Decimal("50.00")
    assert stats["total_net_pnl"] == Decimal("420.00")
    assert stats["total_charges"] == Decimal("80.00")
    assert stats["profit_factor"] is not None


def test_compute_calibration_buckets_and_brier() -> None:
    samples = [(0.85, 1), (0.9, 1), (0.7, 0), (0.3, 0)]
    buckets, brier, low_sample = compute_calibration_buckets(samples, min_sample_size=20)
    assert len(buckets) == 5
    assert low_sample is True
    assert brier is not None
    assert 0.0 <= brier <= 1.0
    high_bucket = next(b for b in buckets if b["bucket"] == "0.8-1.0")
    assert high_bucket["count"] == 2
    assert high_bucket["actual_win_rate"] == 1.0


@pytest.mark.asyncio
async def test_advisory_lock_blocks_concurrent_holder(db_session: AsyncSession) -> None:
    async with advisory_lock(db_session, 999111) as first:
        assert first is True
        async with advisory_lock(db_session, 999111) as second:
            assert second is False
    # Released after context exits
    async with advisory_lock(db_session, 999111) as third:
        assert third is True


def test_create_scheduler_registers_morning_and_evening_jobs() -> None:
    scheduler = create_scheduler()
    job_ids = {job.id for job in scheduler.get_jobs()}
    assert "morning_ist_job" in job_ids
    assert "evening_ist_job" in job_ids
