"""Deterministic entity linker mapping sanitized news text to NSE stock symbols."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from rapidfuzz import fuzz

from app.domains.news.models import EntityMatchMethod

if TYPE_CHECKING:
    from collections.abc import Sequence


class StockEntityLike(Protocol):
    """Structural protocol satisfied by both ORM ``Stock`` and in-memory ``SeedStock``."""

    @property
    def symbol(self) -> str: ...

    @property
    def company_name(self) -> str: ...

    @property
    def aliases_json(self) -> list[str]: ...

    @property
    def is_index(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class EntityMatch:
    """A resolved stock symbol match for a news article."""

    symbol: str
    match_method: EntityMatchMethod
    confidence: Decimal


def _word_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)


def _strip_exchange_suffix(symbol: str) -> str:
    return symbol.split(".", maxsplit=1)[0].strip()


def link_entities(
    title: str,
    summary: str | None,
    stocks: Sequence[StockEntityLike],
    *,
    fuzzy_threshold: float = 90.0,
) -> list[EntityMatch]:
    """Link ``title`` / ``summary`` against active ``stocks``.

    Priority:
    1. Exact symbol root (e.g. ``TCS``, ``INFY``, ``RELIANCE``)
    2. Exact company name
    3. Exact alias from ``Stock.aliases_json``
    4. High-threshold fuzzy title match on company name (fallback)
    """
    combined = f"{title} {summary or ''}".strip()
    if not combined or not stocks:
        return []

    title_lower = title.lower()
    matches: list[EntityMatch] = []

    for stock in stocks:
        if stock.is_index:
            continue

        root = _strip_exchange_suffix(stock.symbol)
        # Avoid matching tiny/common English tokens unless written in uppercase in text
        if len(root) >= 3 and _word_pattern(root).search(combined):
            if len(root) <= 4 and not re.search(rf"(?<![A-Za-z0-9]){re.escape(root)}(?![A-Za-z0-9])", combined):
                pass
            else:
                matches.append(
                    EntityMatch(
                        symbol=stock.symbol,
                        match_method=EntityMatchMethod.EXACT_SYMBOL,
                        confidence=Decimal("1.0000"),
                    )
                )
                continue

        company_name = stock.company_name.strip()
        if len(company_name) >= 4 and _word_pattern(company_name).search(combined):
            matches.append(
                EntityMatch(
                    symbol=stock.symbol,
                    match_method=EntityMatchMethod.COMPANY_NAME,
                    confidence=Decimal("0.9500"),
                )
            )
            continue

        alias_matched = False
        for alias in stock.aliases_json or []:
            cleaned = str(alias).strip()
            if len(cleaned) >= 3 and _word_pattern(cleaned).search(combined):
                matches.append(
                    EntityMatch(
                        symbol=stock.symbol,
                        match_method=EntityMatchMethod.ALIAS,
                        confidence=Decimal("0.9000"),
                    )
                )
                alias_matched = True
                break
        if alias_matched:
            continue

        if len(company_name) >= 6:
            score = float(fuzz.partial_ratio(company_name.lower(), title_lower))
            if score >= fuzzy_threshold:
                confidence = Decimal(str(round(score / 100.0, 4))).quantize(Decimal("0.0001"))
                matches.append(
                    EntityMatch(
                        symbol=stock.symbol,
                        match_method=EntityMatchMethod.FUZZY_TITLE,
                        confidence=confidence,
                    )
                )

    return matches
