"""Integration tests for Phase 2 trading ledger, deadlines, splits, and 60-day replay."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from app.core.clock import IST, SimulationClock
from app.core.market_calendar import get_trading_days
from app.domains.competitions.crud import competition_crud
from app.domains.competitions.models import CompetitionMode, CompetitionStatus
from app.domains.competitions.schemas import CompetitionCreate
from app.domains.market_data.models import MarketCandle
from app.domains.replay.schemas import ReplayMode, ReplayRunRequest
from app.domains.replay.service import ReplayRunner
from app.domains.trading import service as trading_service
from app.domains.trading.crud import portfolio_crud, trading_crud
from app.domains.trading.models import (
    DecisionAction,
    DecisionStatus,
    OrderSide,
    OrderStatus,
    OrderType,
    PortfolioOwnerType,
    PositionStatus,
)
from app.domains.trading.schemas import DecisionSubmitRequest

if TYPE_CHECKING:
    from httpx import AsyncClient
    from sqlalchemy.ext.asyncio import AsyncSession


async def _seed_candles(
    db: AsyncSession,
    *,
    symbol: str,
    days: list[date],
    start_price: Decimal = Decimal("1000.00"),
    step: Decimal = Decimal("3.00"),
    split_on_idx: int | None = None,
    split_ratio: Decimal = Decimal("2"),
) -> None:
    price = start_price
    for i, d in enumerate(days):
        split_val = split_ratio if (split_on_idx is not None and i == split_on_idx) else Decimal("0")
        if split_val > Decimal("1"):
            price = (price / split_val).quantize(Decimal("0.01"))
        candle = MarketCandle(
            provider="yfinance",
            symbol=symbol,
            interval="1d",
            candle_date=d,
            open_price=price,
            high_price=price + Decimal("15.00"),
            low_price=price - Decimal("10.00"),
            close_price=price + step,
            adj_close=price + step,
            volume=100_000 + i * 500,
            stock_splits=split_val,
            is_valid=True,
        )
        db.add(candle)
        price = price + step
    await db.flush()


@pytest.mark.asyncio
async def test_trading_endpoints_require_auth(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/trading/decisions",
        json={
            "competition_id": "00000000-0000-0000-0000-000000000001",
            "action": "NO_TRADE",
        },
    )
    assert resp.status_code == 401
    body = resp.json()
    assert body["success"] is False
    assert body["data"] is None
    assert body["error"]["code"] == "HTTP_401"


@pytest.mark.asyncio
async def test_health_uses_common_api_response_envelope(client: AsyncClient) -> None:
    resp = await client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["error"] is None
    assert "status" in body["data"]
    assert "version" in body["data"]

    root_resp = await client.get("/")
    assert root_resp.status_code == 200
    root_body = root_resp.json()
    assert root_body["success"] is True
    assert root_body["error"] is None
    assert "message" in root_body["data"]


@pytest.mark.asyncio
async def test_human_deadline_enforcement_0900_ist(db_session: AsyncSession) -> None:
    comp = await competition_crud.create_competition(
        db_session,
        obj_in=CompetitionCreate(
            name="Deadline Test",
            mode=CompetitionMode.LIVE,
            starting_capital=Decimal("100000.00"),
            status=CompetitionStatus.ACTIVE,
        ),
        commit=False,
    )
    exec_day = date(2026, 12, 28)  # Monday
    portfolios = await trading_service.ensure_competition_portfolios(
        db_session,
        competition=comp,
        initial_date=date(2026, 12, 25),
    )
    human = next(p for p in portfolios if p.owner_type == PortfolioOwnerType.HUMAN.value)

    # Late: 09:05 IST on execution day -> recorded as LATE_NO_TRADE with NO order queued
    late_clock = SimulationClock(datetime.combine(exec_day, time(9, 5), tzinfo=IST).astimezone(UTC))
    dec_late, order_late, _, is_late = await trading_service.submit_decision(
        db_session,
        competition=comp,
        portfolio=human,
        req=DecisionSubmitRequest(
            competition_id=comp.id,
            symbol="TCS.NS",
            action=DecisionAction.BUY,
            decision_date=date(2026, 12, 25),
            execution_date=exec_day,
            reference_price=Decimal("4000.00"),
            stop_loss=Decimal("3900.00"),
            target_price=Decimal("4200.00"),
        ),
        clock=late_clock,
    )
    assert is_late is True
    assert dec_late.status == DecisionStatus.LATE_NO_TRADE.value
    assert dec_late.action == DecisionAction.NO_TRADE.value
    assert order_late is None

    # On-time: 08:45 IST on execution day -> accepted & order queued
    ok_clock = SimulationClock(datetime.combine(exec_day, time(8, 45), tzinfo=IST).astimezone(UTC))
    dec_ok, order_ok, risk_ok, is_late_ok = await trading_service.submit_decision(
        db_session,
        competition=comp,
        portfolio=human,
        req=DecisionSubmitRequest(
            competition_id=comp.id,
            symbol="TCS.NS",
            action=DecisionAction.BUY,
            decision_date=date(2026, 12, 25),
            execution_date=exec_day,
            reference_price=Decimal("4000.00"),
            stop_loss=Decimal("3900.00"),
            target_price=Decimal("4200.00"),
        ),
        clock=ok_clock,
    )
    assert is_late_ok is False
    assert dec_ok.status == DecisionStatus.SUBMITTED.value
    assert order_ok is not None
    assert risk_ok is not None and risk_ok.passed
    assert order_ok.status == OrderStatus.PENDING.value


@pytest.mark.asyncio
async def test_ledger_reconciliation_and_split_adjustment(db_session: AsyncSession) -> None:
    days = get_trading_days(date(2026, 1, 5), date(2026, 1, 9))
    await _seed_candles(db_session, symbol="INFY.NS", days=days, start_price=Decimal("1000"), step=Decimal("5"))
    # Override day 2 to have a 2-for-1 split
    day2 = (
        await db_session.execute(
            __import__("sqlalchemy")
            .select(MarketCandle)
            .where(
                MarketCandle.symbol == "INFY.NS",
                MarketCandle.candle_date == days[2],
            )
        )
    ).scalar_one()
    day2.stock_splits = Decimal("2")
    day2.open_price = Decimal("505.00")
    day2.high_price = Decimal("515.00")
    day2.low_price = Decimal("500.00")
    day2.close_price = Decimal("510.00")
    await db_session.flush()

    comp = await competition_crud.create_competition(
        db_session,
        obj_in=CompetitionCreate(
            name="Split & Ledger Test",
            mode=CompetitionMode.REPLAY,
            starting_capital=Decimal("100000.00"),
            status=CompetitionStatus.ACTIVE,
        ),
        commit=False,
    )
    portfolios = await trading_service.ensure_competition_portfolios(db_session, competition=comp, initial_date=days[0])
    human = next(p for p in portfolios if p.owner_type == PortfolioOwnerType.HUMAN.value)

    order, check = await trading_service.queue_validated_order(
        db_session,
        competition=comp,
        portfolio=human,
        symbol="INFY.NS",
        side=OrderSide.BUY,
        order_type=OrderType.MARKET_NEXT_OPEN,
        reference_price=Decimal("1005.00"),
        limit_price=None,
        stop_loss=Decimal("900.00"),
        target_price=Decimal("1200.00"),
        requested_qty=4,
        decision_date=days[0],
        execution_date=days[1],
    )
    assert order is not None and check.passed

    # Day 1: fill BUY order
    s1 = await trading_service.process_session_for_competition(db_session, competition=comp, trade_date=days[1])
    assert s1.orders_filled == 1
    pos_after_buy = await trading_crud.get_open_position(db_session, portfolio_id=human.id, symbol="INFY.NS")
    assert pos_after_buy is not None
    orig_qty = pos_after_buy.quantity
    orig_entry = pos_after_buy.avg_entry_price

    # Day 2: split adjusts open position preserving value
    s2 = await trading_service.process_session_for_competition(db_session, competition=comp, trade_date=days[2])
    assert s2.splits_adjusted == 1
    await db_session.refresh(pos_after_buy)
    assert pos_after_buy.status == PositionStatus.OPEN.value
    assert pos_after_buy.quantity == orig_qty * 2
    assert abs((pos_after_buy.avg_entry_price * pos_after_buy.quantity) - (orig_entry * orig_qty)) < Decimal("0.05")

    # Verify immutable ledger matches cached cash exactly
    ledger_sum, reconciled = await trading_service.reconcile_portfolio_cash(db_session, human)
    assert reconciled
    assert ledger_sum == human.current_cash


@pytest.mark.asyncio
async def test_60_trading_day_replay_is_deterministic_and_reconciled(db_session: AsyncSession) -> None:
    # Seed 115 calendar days -> ~80 trading days (covers 60+ trading days + indicator warmup)
    start = date(2026, 1, 2)
    end = start + timedelta(days=115)
    all_days = get_trading_days(start, end)
    assert len(all_days) >= 60

    await _seed_candles(
        db_session,
        symbol="NIFTYBEES.NS",
        days=all_days,
        start_price=Decimal("250.00"),
        step=Decimal("0.60"),
    )
    await _seed_candles(
        db_session,
        symbol="RELIANCE.NS",
        days=all_days,
        start_price=Decimal("1200.00"),
        step=Decimal("2.50"),
    )
    await _seed_candles(
        db_session,
        symbol="TCS.NS",
        days=all_days,
        start_price=Decimal("3500.00"),
        step=Decimal("4.00"),
    )

    replay_start = all_days[0]
    replay_end = all_days[59]  # Exactly 60 trading days
    req = ReplayRunRequest(
        name="60-Day Baseline Replay",
        start_date=replay_start,
        end_date=replay_end,
        symbols=["RELIANCE.NS", "TCS.NS"],
        benchmark_symbol="NIFTYBEES.NS",
        starting_capital=Decimal("100000.00"),
        mode=ReplayMode.RULE_BASED_BASELINE,
    )

    runner = ReplayRunner()
    res1 = await runner.run(db_session, req=req)
    res2 = await runner.run(db_session, req=req)

    assert res1.trading_days_processed == 60
    assert res1.competition_id != res2.competition_id
    assert len(res1.portfolios) == 3

    # Every portfolio's ledger must reconcile 100% and match across deterministic reruns
    by_owner_1 = {p.owner_type: p for p in res1.portfolios}
    by_owner_2 = {p.owner_type: p for p in res2.portfolios}
    for owner in ("HUMAN", "AI", "BENCHMARK"):
        p1 = by_owner_1[owner]
        p2 = by_owner_2[owner]
        assert p1.ledger_reconciled
        assert p1.snapshots_count == 60
        assert p1.final_equity == p2.final_equity
        assert p1.final_cash == p2.final_cash

    # Benchmark should have bought NIFTYBEES and appreciated over the 60 rising sessions
    assert by_owner_1["BENCHMARK"].open_positions_count == 1
    assert by_owner_1["BENCHMARK"].final_equity > Decimal("100000.00")

    # Verify portfolio rows isolated per competition
    comps_p1 = await portfolio_crud.list_by_competition(db_session, competition_id=res1.competition_id)
    comps_p2 = await portfolio_crud.list_by_competition(db_session, competition_id=res2.competition_id)
    assert len(comps_p1) == 3
    assert len(comps_p2) == 3
