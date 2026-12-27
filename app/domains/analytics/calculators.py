"""Pure deterministic portfolio & calibration analytics calculators (no FastAPI imports)."""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.domains.trading.models import PortfolioSnapshot, Trade

_Q2 = Decimal("0.01")
_Q4 = Decimal("0.0001")
_TRADING_DAYS_PER_YEAR = 252.0


def _q4(val: float) -> Decimal:
    return Decimal(str(val)).quantize(_Q4, rounding=ROUND_HALF_UP)


def _q2(val: Decimal) -> Decimal:
    return val.quantize(_Q2, rounding=ROUND_HALF_UP)


def compute_equity_metrics(
    snapshots: Sequence[PortfolioSnapshot],
    *,
    starting_capital: Decimal,
    benchmark_return_pct: Decimal | None = None,
    min_sample_size: int = 20,
    risk_free_annual: float = 0.06,
) -> dict[str, Decimal | int | bool | None]:
    """Compute return, volatility, Sharpe, Sortino, max drawdown, and alpha."""
    sample_size = len(snapshots)
    low_sample = sample_size < min_sample_size

    if sample_size == 0:
        return {
            "sample_size": 0,
            "low_sample_warning": True,
            "total_return_pct": Decimal("0.0000"),
            "annualized_volatility_pct": None,
            "sharpe_ratio": None,
            "sortino_ratio": None,
            "max_drawdown_pct": Decimal("0.0000"),
            "alpha_vs_benchmark_pct": None,
        }

    latest_equity = snapshots[-1].total_equity
    total_ret = (
        ((latest_equity - starting_capital) / starting_capital * Decimal("100")).quantize(_Q4)
        if starting_capital > Decimal("0")
        else Decimal("0.0000")
    )

    # Max drawdown from peak equity curve
    peak = starting_capital if starting_capital > Decimal("0") else snapshots[0].total_equity
    max_dd = Decimal("0.0000")
    for snap in snapshots:
        if snap.total_equity > peak:
            peak = snap.total_equity
        if peak > Decimal("0"):
            dd = (peak - snap.total_equity) / peak * Decimal("100")
            if dd > max_dd:
                max_dd = dd

    daily_returns = [float(s.daily_return_pct) / 100.0 for s in snapshots]
    ann_vol: Decimal | None = None
    sharpe: Decimal | None = None
    sortino: Decimal | None = None

    if len(daily_returns) >= 2:
        mean_r = sum(daily_returns) / len(daily_returns)
        var = sum((r - mean_r) ** 2 for r in daily_returns) / (len(daily_returns) - 1)
        std = math.sqrt(var)
        ann_vol = _q4(std * math.sqrt(_TRADING_DAYS_PER_YEAR) * 100.0)

        rf_daily = risk_free_annual / _TRADING_DAYS_PER_YEAR
        excess_mean = mean_r - rf_daily
        if std > 0.0:
            sharpe = _q4((excess_mean / std) * math.sqrt(_TRADING_DAYS_PER_YEAR))

        downside = [r - rf_daily for r in daily_returns if r < rf_daily]
        if downside:
            downside_var = sum(d * d for d in downside) / len(daily_returns)
            downside_std = math.sqrt(downside_var)
            if downside_std > 0.0:
                sortino = _q4((excess_mean / downside_std) * math.sqrt(_TRADING_DAYS_PER_YEAR))

    alpha: Decimal | None = None
    if benchmark_return_pct is not None:
        alpha = (total_ret - benchmark_return_pct).quantize(_Q4)

    return {
        "sample_size": sample_size,
        "low_sample_warning": low_sample,
        "total_return_pct": total_ret,
        "annualized_volatility_pct": ann_vol,
        "sharpe_ratio": sharpe,
        "sortino_ratio": sortino,
        "max_drawdown_pct": max_dd.quantize(_Q4),
        "alpha_vs_benchmark_pct": alpha,
    }


def compute_trade_stats(trades: Sequence[Trade]) -> dict[str, Decimal | int | None]:
    """Compute win rate, profit factor, average win/loss, and fee totals."""
    total = len(trades)
    if total == 0:
        return {
            "total_trades": 0,
            "win_count": 0,
            "loss_count": 0,
            "win_rate_pct": None,
            "avg_win": None,
            "avg_loss": None,
            "profit_factor": None,
            "total_net_pnl": Decimal("0.00"),
            "total_charges": Decimal("0.00"),
        }

    wins = [t.net_pnl for t in trades if t.net_pnl > Decimal("0")]
    losses = [t.net_pnl for t in trades if t.net_pnl < Decimal("0")]
    total_net = sum((t.net_pnl for t in trades), Decimal("0.00"))
    total_charges = sum((t.total_charges for t in trades), Decimal("0.00"))

    gross_win = sum(wins, Decimal("0.00"))
    gross_loss_abs = abs(sum(losses, Decimal("0.00")))

    win_rate = (Decimal(len(wins)) / Decimal(total) * Decimal("100")).quantize(_Q2)
    avg_win = _q2(gross_win / Decimal(len(wins))) if wins else None
    avg_loss = _q2(sum(losses, Decimal("0.00")) / Decimal(len(losses))) if losses else None
    profit_factor = (gross_win / gross_loss_abs).quantize(_Q4) if gross_loss_abs > Decimal("0") else None

    return {
        "total_trades": total,
        "win_count": len(wins),
        "loss_count": len(losses),
        "win_rate_pct": win_rate,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "profit_factor": profit_factor,
        "total_net_pnl": _q2(total_net),
        "total_charges": _q2(total_charges),
    }


def compute_calibration_buckets(
    samples: Sequence[tuple[float, int]],
    *,
    min_sample_size: int = 20,
) -> tuple[list[dict[str, float | int | None]], float | None, bool]:
    """Compute confidence calibration buckets and Brier score.

    Each sample is ``(confidence_0_to_1, outcome_0_or_1)``.
    Returns ``(buckets, brier_score, low_sample_warning)``.
    """
    edges = [(0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.01)]
    buckets: list[dict[str, float | int | None]] = []

    for low, high in edges:
        in_bin = [(c, y) for c, y in samples if low <= c < high]
        label = f"{low:.1f}-{min(high, 1.0):.1f}"
        if not in_bin:
            buckets.append(
                {
                    "bucket": label,
                    "count": 0,
                    "avg_confidence": None,
                    "actual_win_rate": None,
                }
            )
        else:
            avg_c = round(sum(c for c, _ in in_bin) / len(in_bin), 4)
            win_r = round(sum(y for _, y in in_bin) / len(in_bin), 4)
            buckets.append(
                {
                    "bucket": label,
                    "count": len(in_bin),
                    "avg_confidence": avg_c,
                    "actual_win_rate": win_r,
                }
            )

    brier = round(sum((c - y) ** 2 for c, y in samples) / len(samples), 4) if samples else None
    low_sample = len(samples) < min_sample_size
    return buckets, brier, low_sample
