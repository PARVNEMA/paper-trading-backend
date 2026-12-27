"""Unit tests for RSS sanitization, URL/fuzzy deduplication, and entity linking."""

from __future__ import annotations

import uuid

from app.domains.market_data.models import Stock
from app.domains.news.dedup import (
    canonicalize_url,
    compute_content_hash,
    find_fuzzy_duplicate,
    sanitize_text,
)
from app.domains.news.entity_linker import link_entities
from app.domains.news.models import EntityMatchMethod


def test_sanitize_text_strips_html_and_control_chars() -> None:
    raw = "  <b>TCS</b>\x00 wins &amp; signs   <script>alert(1)</script> deal!  "
    cleaned = sanitize_text(raw)
    assert "<" not in cleaned
    assert "\x00" not in cleaned
    assert cleaned == "TCS wins & signs alert(1) deal!"


def test_canonicalize_url_drops_tracking_params_and_fragment() -> None:
    a = "https://Example.COM/markets/story/?utm_source=google&utm_medium=rss&id=42#top"
    b = "https://example.com/markets/story?id=42&fbclid=abc123"
    assert canonicalize_url(a) == "https://example.com/markets/story?id=42"
    assert canonicalize_url(a) == canonicalize_url(b)


def test_compute_content_hash_is_deterministic() -> None:
    h1 = compute_content_hash("Infosys Q3 Results Beat Estimates", "https://example.com/1")
    h2 = compute_content_hash("infosys q3 results beat estimates", "https://EXAMPLE.com/1")
    assert h1 == h2
    assert len(h1) == 64


def test_find_fuzzy_duplicate_detects_reordered_headline() -> None:
    existing_id = uuid.uuid4()
    candidates = [
        (existing_id, "TCS wins $1.5 billion cloud deal from European bank - Economic Times"),
        (uuid.uuid4(), "Reliance Retail opens 50 new stores across India"),
    ]
    matched = find_fuzzy_duplicate(
        "TCS wins $1.5 billion cloud deal from European bank",
        candidates,
        threshold=85.0,
    )
    assert matched == existing_id


def test_entity_linker_matches_symbol_company_and_alias() -> None:
    stocks = [
        Stock(
            symbol="TCS.NS",
            company_name="Tata Consultancy Services",
            aliases_json=["Tata Consultancy"],
            is_active=True,
        ),
        Stock(
            symbol="RELIANCE.NS",
            company_name="Reliance Industries",
            aliases_json=["RIL", "Jio"],
            is_active=True,
        ),
        Stock(
            symbol="^NSEI",
            company_name="NIFTY 50 Index",
            aliases_json=["NIFTY 50"],
            is_active=True,
            is_index=True,
        ),
    ]

    matches_symbol = link_entities("TCS reports strong quarterly growth", None, stocks)
    assert any(m.symbol == "TCS.NS" and m.match_method == EntityMatchMethod.EXACT_SYMBOL for m in matches_symbol)

    matches_alias = link_entities("RIL expands broadband footprint", "Jio sees subscriber growth", stocks)
    assert any(m.symbol == "RELIANCE.NS" and m.match_method == EntityMatchMethod.ALIAS for m in matches_alias)

    # Index symbols should never be entity-linked
    matches_index = link_entities("NIFTY 50 climbs 1% today", None, stocks)
    assert not any(m.symbol == "^NSEI" for m in matches_index)
