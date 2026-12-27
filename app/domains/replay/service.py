"""Framework-agnostic historical ReplayRunner service.

Reuses the exact same trading, risk, execution, ledger, and indicator services
with ``SimulationClock`` stepping strictly chronologically over NSE trading days.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from app.core.clock import IST, SimulationClock
from app.core.market_calendar import get_trading_days, next_trading_day
from app.domains.competitions.crud import competition_crud
from app.domains.competitions.models import CompetitionMode, CompetitionStatus
from app.domains.competitions.schemas import CompetitionCreate
from app.domains.market_data.crud import calendar_crud, candle_crud
from app.domains.market_data.indicators import calculate_indicators
from app.domains.replay.schemas import ReplayMode, ReplayPortfolioResult, ReplayRunRequest, ReplayRunResponse
from app.domains.trading import service as trading_service
from app.domains.trading.crud import portfolio_crud, trading_crud
from app.domains.trading.models import OrderSide, OrderType, PortfolioOwnerType

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.domains.competitions.models import Competition

_TWO_DP = Decimal("0.01")
_FOUR_DP = Decimal("0.0001")


class ReplayRunner:
    """Runs deterministic chronological replays into an isolated ``REPLAY`` competition."""

    async def run(
        self,
        db: AsyncSession,
        *,
        req: ReplayRunRequest,
    ) -> ReplayRunResponse:
        holidays = await calendar_crud.get_holidays(db)
        trading_days = get_trading_days(req.start_date, req.end_date, holidays=holidays)

        competition = await competition_crud.create_competition(
            db,
            obj_in=CompetitionCreate(
                name=req.name,
                description=f"Replay ({req.mode.value}) {req.start_date} -> {req.end_date}",
                mode=CompetitionMode.REPLAY,
                starting_capital=req.starting_capital,
                status=CompetitionStatus.ACTIVE,
            ),
            commit=False,
        )

        initial_date = trading_days[0] if trading_days else req.start_date
        portfolios = await trading_service.ensure_competition_portfolios(
            db,
            competition=competition,
            initial_date=initial_date,
        )
        by_owner = {p.owner_type: p for p in portfolios}
        benchmark_portfolio = by_owner[PortfolioOwnerType.BENCHMARK.value]
        ai_portfolio = by_owner[PortfolioOwnerType.AI.value]

        total_filled = 0
        total_cancelled = 0
        total_expired = 0
        total_exits = 0
        total_splits = 0
        benchmark_seeded = False

        clock = SimulationClock(datetime.combine(initial_date, time(8, 30), tzinfo=IST).astimezone(UTC))

        for idx, trade_date in enumerate(trading_days):
            clock.advance_to(datetime.combine(trade_date, time(18, 0), tzinfo=IST).astimezone(UTC))

            # 1. Execute orders scheduled for <= trade_date, check exits & splits, write daily snapshots
            summary = await trading_service.process_session_for_competition(
                db,
                competition=competition,
                trade_date=trade_date,
            )
            total_filled += summary.orders_filled
            total_cancelled += summary.orders_cancelled
            total_expired += summary.orders_expired
            total_exits += summary.stops_or_targets_triggered
            total_splits += summary.splits_adjusted

            # Don't queue new orders past the end of the replay window
            if idx + 1 >= len(trading_days):
                continue
            exec_date = trading_days[idx + 1]

            # 2. Seed benchmark buy-and-hold order on Day 1
            if not benchmark_seeded:
                bench_candles = await candle_crud.get_candles(
                    db,
                    symbol=req.benchmark_symbol.upper(),
                    end_date=trade_date,
                    limit=1,
                )
                if bench_candles:
                    await trading_service.queue_validated_order(
                        db,
                        competition=competition,
                        portfolio=benchmark_portfolio,
                        symbol=req.benchmark_symbol.upper(),
                        side=OrderSide.BUY,
                        order_type=OrderType.MARKET_NEXT_OPEN,
                        reference_price=bench_candles[-1].close_price,
                        limit_price=None,
                        stop_loss=None,
                        target_price=None,
                        requested_qty=None,
                        decision_date=trade_date,
                        execution_date=exec_date,
                    )
                    benchmark_seeded = True

            # 3. Rule-based baseline strategy for AI portfolio (0 LLM tokens)
            if req.mode == ReplayMode.RULE_BASED_BASELINE:
                await self._run_rule_based_signals(
                    db,
                    competition=competition,
                    portfolio_id=ai_portfolio.id,
                    symbols=req.symbols,
                    decision_date=trade_date,
                    execution_date=exec_date,
                )

        # Build final portfolio summaries
        results: list[ReplayPortfolioResult] = []
        for p in await portfolio_crud.list_by_competition(db, competition_id=competition.id):
            pos_val, equity, unrealized, realized, open_count = await trading_service.compute_portfolio_equity_metrics(
                db, portfolio=p, as_of_date=req.end_date
            )
            ledger_sum, reconciled = await trading_service.reconcile_portfolio_cash(db, p)
            snaps = await trading_crud.list_snapshots(db, portfolio_id=p.id)
            ret_pct = (
                (((equity - p.starting_capital) / p.starting_capital) * Decimal("100")).quantize(
                    _FOUR_DP, rounding=ROUND_HALF_UP
                )
                if p.starting_capital > Decimal("0")
                else Decimal("0.0000")
            )
            results.append(
                ReplayPortfolioResult(
                    portfolio_id=p.id,
                    owner_type=p.owner_type,
                    starting_capital=p.starting_capital,
                    final_cash=p.current_cash,
                    positions_value=pos_val,
                    final_equity=equity,
                    total_return_pct=ret_pct,
                    realized_pnl=realized,
                    unrealized_pnl=unrealized,
                    open_positions_count=open_count,
                    ledger_sum=ledger_sum,
                    ledger_reconciled=reconciled,
                    snapshots_count=len(snaps),
                )
            )

        return ReplayRunResponse(
            competition_id=competition.id,
            mode=req.mode,
            start_date=req.start_date,
            end_date=req.end_date,
            trading_days_processed=len(trading_days),
            total_orders_filled=total_filled,
            total_orders_cancelled=total_cancelled,
            total_orders_expired=total_expired,
            total_stops_or_targets=total_exits,
            total_splits_adjusted=total_splits,
            portfolios=results,
        )

    async def _run_rule_based_signals(
        self,
        db: AsyncSession,
        *,
        competition: Competition,
        portfolio_id: uuid.UUID,
        symbols: list[str],
        decision_date: date,
        execution_date: date,
    ) -> None:
        portfolio = await portfolio_crud.get(db, portfolio_id)
        if portfolio is None:
            return

        for raw_symbol in symbols:
            symbol = raw_symbol.upper()
            candles = await candle_crud.get_candles(
                db,
                symbol=symbol,
                end_date=decision_date,
                limit=60,
            )
            if len(candles) < 20:
                continue
            ind = calculate_indicators(symbol, candles)
            if ind.close_price is None or ind.ema_20 is None or ind.ema_50 is None or ind.rsi_14 is None:
                continue

            open_pos = await trading_crud.get_open_position(db, portfolio_id=portfolio.id, symbol=symbol)
            if open_pos is None:
                if ind.ema_20 > ind.ema_50 and ind.rsi_14 < Decimal("65"):
                    atr = (
                        ind.atr_14
                        if ind.atr_14 is not None and ind.atr_14 > Decimal("0")
                        else ind.close_price * Decimal("0.02")
                    )
                    stop_loss = max(
                        Decimal("0.01"),
                        (ind.close_price - atr * Decimal("2")).quantize(_TWO_DP, rounding=ROUND_HALF_UP),
                    )
                    target = (ind.close_price + atr * Decimal("4")).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
                    if stop_loss < ind.close_price:
                        await trading_service.queue_validated_order(
                            db,
                            competition=competition,
                            portfolio=portfolio,
                            symbol=symbol,
                            side=OrderSide.BUY,
                            order_type=OrderType.MARKET_NEXT_OPEN,
                            reference_price=ind.close_price,
                            limit_price=None,
                            stop_loss=stop_loss,
                            target_price=target,
                            requested_qty=None,
                            decision_date=decision_date,
                            execution_date=execution_date,
                        )
            elif ind.ema_20 < ind.ema_50:
                await trading_service.queue_validated_order(
                    db,
                    competition=competition,
                    portfolio=portfolio,
                    symbol=symbol,
                    side=OrderSide.SELL,
                    order_type=OrderType.MARKET_NEXT_OPEN,
                    reference_price=ind.close_price,
                    limit_price=None,
                    stop_loss=None,
                    target_price=None,
                    requested_qty=open_pos.quantity,
                    decision_date=decision_date,
                    execution_date=execution_date,
                )


# Re-export next_trading_day helper for convenience in callers/tests
__all__ = ["ReplayRunner", "next_trading_day"]
