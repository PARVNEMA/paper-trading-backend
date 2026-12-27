"""Deterministic stock scanner ranking NIFTY 50 symbols down to top candidates.

Uses only frozen snapshot indicator data and pinned news counts (zero LLM calls).
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from app.domains.agents.schemas import ScannerCandidate
from app.domains.market_data.models import DataStatus

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.domains.analysis.models import SnapshotAssetState

_EXCLUDED_SYMBOLS = frozenset({"^NSEI", "NIFTYBEES.NS"})
_SCORE_QUANT = Decimal("0.0001")


def _to_decimal(val: object) -> Decimal | None:
    if val is None:
        return None
    try:
        return Decimal(str(val))
    except Exception:
        return None


def rank_candidates(
    assets: Sequence[SnapshotAssetState],
    news_counts: dict[str, int],
    *,
    max_candidates: int = 6,
) -> list[ScannerCandidate]:
    """Deterministically score and return top ``max_candidates`` tradeable symbols."""
    candidates: list[ScannerCandidate] = []

    for asset in assets:
        symbol = asset.symbol.upper()
        if symbol in _EXCLUDED_SYMBOLS or symbol.startswith("^"):
            continue
        if asset.data_status == DataStatus.PENDING_DATA.value or asset.close_price is None:
            continue

        ind = asset.indicators_json or {}
        ema20 = _to_decimal(ind.get("ema_20"))
        ema50 = _to_decimal(ind.get("ema_50"))
        rsi14 = _to_decimal(ind.get("rsi_14"))
        vol_ratio = _to_decimal(ind.get("volume_ratio_20"))
        n_count = int(news_counts.get(symbol, 0))

        score = Decimal("0")
        reasons: list[str] = []

        # 1. Trend alignment (EMA20 vs EMA50, close vs EMA20)
        if ema20 is not None and ema50 is not None and ema50 > Decimal("0"):
            if ema20 > ema50:
                score += Decimal("2.0")
                reasons.append("Bullish EMA20>EMA50 alignment")
            else:
                score += Decimal("0.5")
                reasons.append("Bearish EMA20<=EMA50 structure")

        if ema20 is not None and asset.close_price > ema20:
            score += Decimal("1.0")
            reasons.append("Price above EMA20")

        # 2. RSI positioning (momentum sweet spot or mean-reversion extremes)
        if rsi14 is not None:
            if Decimal("45") <= rsi14 <= Decimal("68"):
                score += Decimal("1.5")
                reasons.append(f"Constructive RSI14 ({rsi14:.1f})")
            elif rsi14 < Decimal("32"):
                score += Decimal("1.25")
                reasons.append(f"Oversold RSI14 ({rsi14:.1f})")
            elif rsi14 > Decimal("75"):
                score += Decimal("0.75")
                reasons.append(f"Extended RSI14 ({rsi14:.1f})")

        # 3. Relative volume participation
        if vol_ratio is not None:
            if vol_ratio >= Decimal("1.5"):
                score += Decimal("2.0")
                reasons.append(f"High volume ratio ({vol_ratio:.2f}x)")
            elif vol_ratio >= Decimal("1.1"):
                score += Decimal("1.0")
                reasons.append(f"Above-avg volume ratio ({vol_ratio:.2f}x)")

        # 4. News catalyst presence (capped so noisy headlines don't dominate)
        if n_count > 0:
            news_bonus = min(Decimal(n_count) * Decimal("0.75"), Decimal("3.0"))
            score += news_bonus
            reasons.append(f"{n_count} linked news item(s)")

        candidates.append(
            ScannerCandidate(
                symbol=symbol,
                score=score.quantize(_SCORE_QUANT),
                close_price=asset.close_price,
                rsi_14=rsi14,
                volume_ratio_20=vol_ratio,
                news_count=n_count,
                reasons=reasons,
            )
        )

    # Sort deterministically: highest score first, then symbol ascending.
    candidates.sort(key=lambda c: (-c.score, c.symbol))
    return candidates[:max_candidates]
