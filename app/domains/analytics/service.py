"""Framework-agnostic analytics service (equity curves, leaderboard, calibration)."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from app.core.config import get_settings
from app.core.exceptions import NotFoundException
from app.domains.analytics.calculators import (
    compute_calibration_buckets,
    compute_equity_metrics,
    compute_trade_stats,
)
from app.domains.analytics.crud import analytics_crud
from app.domains.analytics.schemas import (
    CalibrationBucketResponse,
    CalibrationResponse,
    CompetitionLeaderboardResponse,
    EquityPointResponse,
    LeaderboardEntryResponse,
    PortfolioAnalyticsResponse,
    PortfolioMetricsResponse,
    TradeStatsResponse,
)
from app.domains.competitions.crud import competition_crud
from app.domains.competitions.exceptions import CompetitionNotFoundException
from app.domains.trading.models import PortfolioOwnerType

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession


class AnalyticsService:
    """Computes risk-adjusted metrics, leaderboards, and AI calibration stats."""

    async def _get_benchmark_return(self, db: AsyncSession, competition_id: UUID) -> Decimal | None:
        portfolios = await analytics_crud.list_competition_portfolios(db, competition_id)
        bench = next((p for p in portfolios if p.owner_type == PortfolioOwnerType.BENCHMARK.value), None)
        if bench is None or bench.starting_capital <= Decimal("0"):
            return None
        snaps = await analytics_crud.get_portfolio_snapshots(db, bench.id)
        if not snaps:
            return None
        return ((snaps[-1].total_equity - bench.starting_capital) / bench.starting_capital * Decimal("100")).quantize(
            Decimal("0.0001")
        )

    async def get_portfolio_analytics(self, db: AsyncSession, portfolio_id: UUID) -> PortfolioAnalyticsResponse:
        portfolio = await analytics_crud.get_portfolio(db, portfolio_id)
        if portfolio is None:
            raise NotFoundException(detail=f"Portfolio '{portfolio_id}' not found", error_code="PORTFOLIO_NOT_FOUND")

        settings = get_settings()
        snaps = await analytics_crud.get_portfolio_snapshots(db, portfolio.id)
        trades = await analytics_crud.get_portfolio_trades(db, portfolio.id)
        bench_ret = await self._get_benchmark_return(db, portfolio.competition_id)

        metrics_dict = compute_equity_metrics(
            snaps,
            starting_capital=portfolio.starting_capital,
            benchmark_return_pct=(
                bench_ret if portfolio.owner_type != PortfolioOwnerType.BENCHMARK.value else Decimal("0")
            ),
            min_sample_size=settings.ANALYTICS_MIN_SAMPLE_SIZE,
        )
        trade_dict = compute_trade_stats(trades)

        return PortfolioAnalyticsResponse(
            portfolio_id=portfolio.id,
            competition_id=portfolio.competition_id,
            owner_type=portfolio.owner_type,
            name=portfolio.name,
            starting_capital=portfolio.starting_capital,
            current_cash=portfolio.current_cash,
            metrics=PortfolioMetricsResponse(**metrics_dict),  # type: ignore[arg-type]
            trade_stats=TradeStatsResponse(**trade_dict),  # type: ignore[arg-type]
            equity_curve=[
                EquityPointResponse(
                    snapshot_date=s.snapshot_date,
                    total_equity=s.total_equity,
                    daily_return_pct=s.daily_return_pct,
                    drawdown_pct=s.drawdown_pct,
                )
                for s in snaps
            ],
        )

    async def get_competition_leaderboard(
        self,
        db: AsyncSession,
        competition_id: UUID,
    ) -> CompetitionLeaderboardResponse:
        comp = await competition_crud.get(db, competition_id)
        if comp is None:
            raise CompetitionNotFoundException(str(competition_id))

        settings = get_settings()
        portfolios = await analytics_crud.list_competition_portfolios(db, competition_id)
        bench_ret = await self._get_benchmark_return(db, competition_id)

        raw_entries: list[LeaderboardEntryResponse] = []
        for portfolio in portfolios:
            snaps = await analytics_crud.get_portfolio_snapshots(db, portfolio.id)
            trades = await analytics_crud.get_portfolio_trades(db, portfolio.id)
            metrics = compute_equity_metrics(
                snaps,
                starting_capital=portfolio.starting_capital,
                benchmark_return_pct=(
                    bench_ret if portfolio.owner_type != PortfolioOwnerType.BENCHMARK.value else Decimal("0")
                ),
                min_sample_size=settings.ANALYTICS_MIN_SAMPLE_SIZE,
            )
            t_stats = compute_trade_stats(trades)
            current_eq = snaps[-1].total_equity if snaps else portfolio.current_cash

            raw_entries.append(
                LeaderboardEntryResponse(
                    rank=0,
                    portfolio_id=portfolio.id,
                    owner_type=portfolio.owner_type,
                    name=portfolio.name,
                    current_equity=current_eq,
                    total_return_pct=metrics["total_return_pct"],  # type: ignore[arg-type]
                    alpha_vs_benchmark_pct=metrics["alpha_vs_benchmark_pct"],  # type: ignore[arg-type]
                    sharpe_ratio=metrics["sharpe_ratio"],  # type: ignore[arg-type]
                    sortino_ratio=metrics["sortino_ratio"],  # type: ignore[arg-type]
                    max_drawdown_pct=metrics["max_drawdown_pct"],  # type: ignore[arg-type]
                    total_trades=int(t_stats["total_trades"] or 0),
                    win_rate_pct=t_stats["win_rate_pct"],  # type: ignore[arg-type]
                    low_sample_warning=bool(metrics["low_sample_warning"]),
                )
            )

        raw_entries.sort(key=lambda e: (-e.total_return_pct, e.max_drawdown_pct, e.owner_type))
        for idx, entry in enumerate(raw_entries, start=1):
            entry.rank = idx

        return CompetitionLeaderboardResponse(
            competition_id=competition_id,
            benchmark_return_pct=bench_ret,
            entries=raw_entries,
        )

    async def get_ai_calibration(self, db: AsyncSession, competition_id: UUID) -> CalibrationResponse:
        comp = await competition_crud.get(db, competition_id)
        if comp is None:
            raise CompetitionNotFoundException(str(competition_id))

        settings = get_settings()
        portfolios = await analytics_crud.list_competition_portfolios(db, competition_id)
        ai_portfolio = next((p for p in portfolios if p.owner_type == PortfolioOwnerType.AI.value), None)
        decisions = await analytics_crud.get_ai_decisions_for_calibration(db, competition_id)
        trades = await analytics_crud.get_portfolio_trades(db, ai_portfolio.id) if ai_portfolio else []

        # Match AI decisions to closed trades with the same symbol and entry_date >= execution_date
        samples: list[tuple[float, int]] = []
        used_trade_ids: set[UUID] = set()
        for dec in decisions:
            if dec.confidence is None or dec.symbol is None:
                continue
            matched = next(
                (
                    t
                    for t in trades
                    if t.id not in used_trade_ids
                    and t.symbol.upper() == dec.symbol.upper()
                    and t.entry_date >= dec.execution_date
                ),
                None,
            )
            if matched is not None:
                used_trade_ids.add(matched.id)
                outcome = 1 if matched.net_pnl > Decimal("0") else 0
                samples.append((float(dec.confidence), outcome))

        buckets, brier, low_sample = compute_calibration_buckets(
            samples,
            min_sample_size=settings.ANALYTICS_MIN_SAMPLE_SIZE,
        )
        return CalibrationResponse(
            competition_id=competition_id,
            evaluated_decisions=len(samples),
            brier_score=brier,
            low_sample_warning=low_sample,
            buckets=[CalibrationBucketResponse(**b) for b in buckets],  # type: ignore[arg-type]
        )


analytics_service = AnalyticsService()
