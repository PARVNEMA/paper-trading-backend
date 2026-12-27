"""Pydantic v2 schemas for the analytics domain."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field


class EquityPointResponse(BaseModel):
    """Single point on a portfolio's daily equity curve."""

    snapshot_date: date
    total_equity: Decimal
    daily_return_pct: Decimal
    drawdown_pct: Decimal


class PortfolioMetricsResponse(BaseModel):
    """Risk-adjusted return metrics with explicit sample-size guard."""

    sample_size: int
    low_sample_warning: bool
    total_return_pct: Decimal
    annualized_volatility_pct: Decimal | None = None
    sharpe_ratio: Decimal | None = None
    sortino_ratio: Decimal | None = None
    max_drawdown_pct: Decimal
    alpha_vs_benchmark_pct: Decimal | None = None


class TradeStatsResponse(BaseModel):
    """Closed round-trip trade performance breakdown."""

    total_trades: int
    win_count: int
    loss_count: int
    win_rate_pct: Decimal | None = None
    avg_win: Decimal | None = None
    avg_loss: Decimal | None = None
    profit_factor: Decimal | None = None
    total_net_pnl: Decimal
    total_charges: Decimal


class PortfolioAnalyticsResponse(BaseModel):
    """Full analytics bundle for a single portfolio."""

    portfolio_id: UUID
    competition_id: UUID
    owner_type: str
    name: str
    starting_capital: Decimal
    current_cash: Decimal
    metrics: PortfolioMetricsResponse
    trade_stats: TradeStatsResponse
    equity_curve: list[EquityPointResponse] = Field(default_factory=list)


class LeaderboardEntryResponse(BaseModel):
    """Single row in a competition side-by-side leaderboard."""

    rank: int
    portfolio_id: UUID
    owner_type: str
    name: str
    current_equity: Decimal
    total_return_pct: Decimal
    alpha_vs_benchmark_pct: Decimal | None = None
    sharpe_ratio: Decimal | None = None
    sortino_ratio: Decimal | None = None
    max_drawdown_pct: Decimal
    total_trades: int
    win_rate_pct: Decimal | None = None
    low_sample_warning: bool


class CompetitionLeaderboardResponse(BaseModel):
    """Side-by-side Human vs AI vs NIFTY 50 leaderboard."""

    competition_id: UUID
    benchmark_return_pct: Decimal | None = None
    entries: list[LeaderboardEntryResponse] = Field(default_factory=list)


class CalibrationBucketResponse(BaseModel):
    """One confidence bin comparing predicted confidence vs realized win rate."""

    bucket: str
    count: int
    avg_confidence: float | None = None
    actual_win_rate: float | None = None


class CalibrationResponse(BaseModel):
    """AI confidence calibration summary with Brier score and sample-size guard."""

    competition_id: UUID
    evaluated_decisions: int
    brier_score: float | None = None
    low_sample_warning: bool
    buckets: list[CalibrationBucketResponse] = Field(default_factory=list)


class SchedulerStatusResponse(BaseModel):
    """Operational status for the APScheduler IST automation jobs."""

    enabled: bool
    running: bool
    timezone: str
    morning_time_ist: str
    evening_time_ist: str
