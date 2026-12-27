"""Integration tests for analytics leaderboard, portfolio metrics, and AI calibration."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from app.domains.analytics.service import analytics_service
from app.domains.competitions.models import Competition, CompetitionMode
from app.domains.trading.models import (
    DecisionAction,
    DecisionStatus,
    Portfolio,
    PortfolioOwnerType,
    PortfolioSnapshot,
    Trade,
    TradingDecision,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_leaderboard_alpha_and_ai_calibration(db_session: AsyncSession) -> None:
    comp = Competition(
        name="Phase 5 Analytics Comp",
        mode=CompetitionMode.LIVE.value,
        starting_capital=Decimal("100000.00"),
    )
    db_session.add(comp)
    await db_session.flush()

    human = Portfolio(
        competition_id=comp.id,
        owner_type=PortfolioOwnerType.HUMAN.value,
        name="Human",
        starting_capital=Decimal("100000.00"),
        current_cash=Decimal("105000.00"),
    )
    ai = Portfolio(
        competition_id=comp.id,
        owner_type=PortfolioOwnerType.AI.value,
        name="AI",
        starting_capital=Decimal("100000.00"),
        current_cash=Decimal("108000.00"),
    )
    bench = Portfolio(
        competition_id=comp.id,
        owner_type=PortfolioOwnerType.BENCHMARK.value,
        name="NIFTY 50",
        starting_capital=Decimal("100000.00"),
        current_cash=Decimal("102000.00"),
    )
    db_session.add_all([human, ai, bench])
    await db_session.flush()

    db_session.add_all(
        [
            PortfolioSnapshot(
                portfolio_id=human.id,
                snapshot_date=date(2026, 12, 24),
                cash_balance=Decimal("105000.00"),
                positions_value=Decimal("0.00"),
                total_equity=Decimal("105000.00"),
                daily_return_pct=Decimal("5.0000"),
            ),
            PortfolioSnapshot(
                portfolio_id=ai.id,
                snapshot_date=date(2026, 12, 24),
                cash_balance=Decimal("108000.00"),
                positions_value=Decimal("0.00"),
                total_equity=Decimal("108000.00"),
                daily_return_pct=Decimal("8.0000"),
            ),
            PortfolioSnapshot(
                portfolio_id=bench.id,
                snapshot_date=date(2026, 12, 24),
                cash_balance=Decimal("102000.00"),
                positions_value=Decimal("0.00"),
                total_equity=Decimal("102000.00"),
                daily_return_pct=Decimal("2.0000"),
            ),
            TradingDecision(
                competition_id=comp.id,
                portfolio_id=ai.id,
                owner_type=PortfolioOwnerType.AI.value,
                symbol="TCS.NS",
                action=DecisionAction.BUY.value,
                decision_date=date(2026, 12, 20),
                execution_date=date(2026, 12, 21),
                submitted_at_utc=datetime(2026, 12, 21, 3, 0, tzinfo=UTC),
                deadline_utc=datetime(2026, 12, 21, 3, 30, tzinfo=UTC),
                status=DecisionStatus.REVEALED.value,
                confidence=Decimal("0.8200"),
            ),
            Trade(
                portfolio_id=ai.id,
                symbol="TCS.NS",
                quantity=10,
                entry_date=date(2026, 12, 21),
                exit_date=date(2026, 12, 24),
                entry_price=Decimal("4000.00"),
                exit_price=Decimal("4800.00"),
                gross_pnl=Decimal("8040.00"),
                total_charges=Decimal("40.00"),
                net_pnl=Decimal("8000.00"),
                exit_reason="TARGET",
            ),
        ]
    )
    await db_session.commit()

    board = await analytics_service.get_competition_leaderboard(db_session, comp.id)
    assert board.benchmark_return_pct == Decimal("2.0000")
    assert [e.owner_type for e in board.entries] == ["AI", "HUMAN", "BENCHMARK"]
    assert board.entries[0].alpha_vs_benchmark_pct == Decimal("6.0000")
    assert board.entries[1].alpha_vs_benchmark_pct == Decimal("3.0000")

    cal = await analytics_service.get_ai_calibration(db_session, comp.id)
    assert cal.evaluated_decisions == 1
    assert cal.low_sample_warning is True
    assert cal.brier_score is not None

    p_analytics = await analytics_service.get_portfolio_analytics(db_session, ai.id)
    assert p_analytics.trade_stats.total_trades == 1
    assert p_analytics.trade_stats.win_rate_pct == Decimal("100.00")
    assert len(p_analytics.equity_curve) == 1
