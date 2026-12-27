"""Deterministic citation and decision integrity validators."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from app.domains.agents.models import ValidationStatus

if TYPE_CHECKING:
    from collections.abc import Iterable


def validate_citations_and_decision(
    *,
    decision: dict[str, Any],
    valid_news_ids: Iterable[str],
) -> tuple[str, dict[str, Any], list[str]]:
    """Verify every cited news ID exists in the frozen snapshot and risk levels hold.

    Returns ``(validation_status, normalized_decision, errors)``.
    Hallucinated IDs or invalid BUY risk levels downgrade the decision to ``NO_TRADE``.
    """
    allowed = {str(nid).strip() for nid in valid_news_ids if str(nid).strip()}
    raw_cited = decision.get("cited_news_item_ids") or []
    cited = {str(nid).strip() for nid in raw_cited if str(nid).strip()}
    errors: list[str] = []

    hallucinated = sorted(cited - allowed)
    if hallucinated:
        errors.append(f"Hallucinated news IDs not in snapshot: {hallucinated}")
        return (
            ValidationStatus.INVALID_EVIDENCE.value,
            {
                **decision,
                "action": "NO_TRADE",
                "confidence": 0.0,
                "cited_news_item_ids": sorted(cited & allowed),
            },
            errors,
        )

    action = str(decision.get("action", "NO_TRADE")).upper()
    if action == "BUY":
        stop_raw = decision.get("stop_loss")
        target_raw = decision.get("target_price")
        try:
            stop = Decimal(str(stop_raw)) if stop_raw is not None else None
        except Exception:
            stop = None
        if stop is None or stop <= Decimal("0"):
            errors.append("BUY decision missing valid positive stop_loss")
            return (
                ValidationStatus.SCHEMA_ERROR.value,
                {**decision, "action": "NO_TRADE", "confidence": 0.0},
                errors,
            )
        if target_raw is not None:
            try:
                target = Decimal(str(target_raw))
            except Exception:
                target = None
            if target is None or target <= stop:
                errors.append("BUY decision target_price must be greater than stop_loss")
                return (
                    ValidationStatus.SCHEMA_ERROR.value,
                    {**decision, "action": "NO_TRADE", "confidence": 0.0},
                    errors,
                )

    if action == "NO_TRADE":
        return ValidationStatus.NO_TRADE.value, decision, errors
    return ValidationStatus.VALID.value, decision, errors
