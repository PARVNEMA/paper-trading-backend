"""Integration tests for Phase 3 RSS news ingestion and frozen point-in-time snapshots."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select

from app.domains.analysis.controller import analysis_controller
from app.domains.analysis.schemas import SnapshotCreateRequest
from app.domains.analysis.service import SnapshotBuilder
from app.domains.competitions.crud import competition_crud
from app.domains.competitions.models import CompetitionMode, CompetitionStatus
from app.domains.competitions.schemas import CompetitionCreate
from app.domains.market_data.models import MarketCandle, Stock
from app.domains.news.controller import news_controller
from app.domains.news.providers.base import RawFeedEntry
from app.domains.news.service import NewsService
from app.domains.system_events.models import SystemEvent

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class FakeNewsFeedProvider:
    """Deterministic in-memory RSS feed provider making zero network calls."""

    def __init__(self, feeds: dict[str, tuple[str, list[RawFeedEntry]] | Exception]) -> None:
        self.feeds = feeds

    async def fetch_feed(self, feed_url: str, *, max_items: int = 30) -> tuple[str, list[RawFeedEntry]]:
        value = self.feeds[feed_url]
        if isinstance(value, Exception):
            raise value
        source_name, entries = value
        return source_name, entries[:max_items]


@pytest.mark.asyncio
async def test_news_sync_dedup_entity_link_and_failure_degradation(db_session: AsyncSession) -> None:
    db_session.add_all(
        [
            Stock(
                symbol="TCS.NS",
                company_name="Tata Consultancy Services",
                aliases_json=["Tata Consultancy"],
                is_active=True,
            ),
            Stock(
                symbol="INFY.NS",
                company_name="Infosys",
                aliases_json=["Infy"],
                is_active=True,
            ),
        ]
    )
    await db_session.flush()

    t0 = datetime(2026, 12, 24, 3, 0, tzinfo=UTC)
    feed_ok = "https://example.com/rss-ok.xml"
    feed_bad = "https://example.com/rss-bad.xml"

    provider = FakeNewsFeedProvider(
        {
            feed_ok: (
                "Mock Finance Wire",
                [
                    RawFeedEntry(
                        source_name="Mock Finance Wire",
                        source_url=feed_ok,
                        article_url="https://news.example.com/tcs-deal?utm_source=rss",
                        title="<b>TCS</b> signs major cloud transformation deal in Europe",
                        summary="Tata Consultancy Services announced a multi-year contract.",
                        published_at=t0 - timedelta(hours=2),
                    ),
                    # Exact canonical URL duplicate
                    RawFeedEntry(
                        source_name="Mock Finance Wire",
                        source_url=feed_ok,
                        article_url="https://news.example.com/tcs-deal?fbclid=xyz",
                        title="TCS signs major cloud transformation deal in Europe",
                        summary=None,
                        published_at=t0 - timedelta(hours=2),
                    ),
                    # Fuzzy duplicate from another URL
                    RawFeedEntry(
                        source_name="Mock Finance Wire",
                        source_url=feed_ok,
                        article_url="https://other.example.com/tcs-europe-cloud-contract",
                        title="TCS signs major cloud transformation deal in Europe - Markets",
                        summary=None,
                        published_at=t0 - timedelta(hours=1),
                    ),
                    # Missing timestamp article (must stay timestamp_missing=True)
                    RawFeedEntry(
                        source_name="Mock Finance Wire",
                        source_url=feed_ok,
                        article_url="https://news.example.com/infosys-update",
                        title="Infosys raises FY27 revenue guidance",
                        summary=None,
                        published_at=None,
                    ),
                    # Future-dated article (must be excluded by cutoff_utc!)
                    RawFeedEntry(
                        source_name="Mock Finance Wire",
                        source_url=feed_ok,
                        article_url="https://news.example.com/future-leak",
                        title="TCS announces surprise future merger",
                        summary=None,
                        published_at=t0 + timedelta(hours=5),
                    ),
                    # Unlinked article (must NOT be stored — keeps news_items lean)
                    RawFeedEntry(
                        source_name="Mock Finance Wire",
                        source_url=feed_ok,
                        article_url="https://news.example.com/weather-update",
                        title="Monsoon forecast remains normal across western coast",
                        summary=None,
                        published_at=t0 - timedelta(hours=1),
                    ),
                ],
            ),
            feed_bad: RuntimeError("HTTP 503 Service Unavailable"),
        }
    )

    service = NewsService(provider=provider)
    result = await service.sync_feeds(
        db_session,
        feed_urls=[feed_ok, feed_bad],
        now_utc=t0,
    )
    await db_session.commit()

    assert result.feeds_requested == 2
    assert result.feeds_succeeded == 1
    assert result.feeds_failed == 1
    assert result.total_fetched == 6
    assert result.total_inserted == 3  # 1 exact URL dup + 1 fuzzy dup + 1 unlinked article skipped
    assert result.total_duplicates_url == 1
    assert result.total_duplicates_fuzzy == 1
    assert result.entity_links_created >= 3
    assert len(result.warnings) == 1

    # Confirm failure logged to system_events
    events = list((await db_session.execute(select(SystemEvent))).scalars().all())
    assert any(e.event_type == "NEWS_FEED_FAILED" for e in events)

    # Point-in-time query excludes duplicate AND future-dated article
    items_t0, total_t0 = await news_controller.list_news(
        db_session,
        symbol="TCS.NS",
        cutoff_utc=t0,
        lookback_hours=72,
    )
    assert total_t0 == 1
    assert items_t0[0].title == "TCS signs major cloud transformation deal in Europe"
    assert items_t0[0].entity_links[0].symbol == "TCS.NS"

    # Infosys article with missing timestamp is explicitly flagged
    infy_items, infy_total = await news_controller.list_news(
        db_session,
        symbol="INFY.NS",
        cutoff_utc=t0,
        lookback_hours=72,
    )
    assert infy_total == 1
    assert infy_items[0].timestamp_missing is True


@pytest.mark.asyncio
async def test_frozen_snapshot_point_in_time_and_immutability(db_session: AsyncSession) -> None:
    comp = await competition_crud.create_competition(
        db_session,
        obj_in=CompetitionCreate(
            name="Snapshot Test Comp",
            mode=CompetitionMode.LIVE,
            starting_capital=Decimal("100000.00"),
            status=CompetitionStatus.ACTIVE,
        ),
        commit=False,
    )
    db_session.add(
        Stock(
            symbol="TCS.NS",
            company_name="Tata Consultancy Services",
            aliases_json=[],
            is_active=True,
        )
    )
    cutoff = datetime(2026, 12, 24, 3, 30, tzinfo=UTC)
    trade_day = date(2026, 12, 23)

    # Seed 30 candles fetched BEFORE cutoff
    for i in range(30):
        d = date(2026, 11, 20) + timedelta(days=i)
        base = Decimal("4000") + Decimal(i * 5)
        db_session.add(
            MarketCandle(
                provider="yfinance",
                symbol="TCS.NS",
                interval="1d",
                candle_date=d,
                open_price=base,
                high_price=base + Decimal("20"),
                low_price=base - Decimal("10"),
                close_price=base + Decimal("10"),
                adj_close=base + Decimal("10"),
                volume=100_000,
                is_valid=True,
                fetched_at=cutoff - timedelta(hours=1),
            )
        )

    # Seed one candle fetched AFTER cutoff (must NOT leak into snapshot!)
    db_session.add(
        MarketCandle(
            provider="yfinance",
            symbol="TCS.NS",
            interval="1d",
            candle_date=trade_day,
            open_price=Decimal("9999"),
            high_price=Decimal("9999"),
            low_price=Decimal("9999"),
            close_price=Decimal("9999"),
            adj_close=Decimal("9999"),
            volume=999_999,
            is_valid=True,
            fetched_at=cutoff + timedelta(hours=2),
        )
    )
    await db_session.flush()

    # Ingest one news item BEFORE cutoff and one AFTER cutoff
    feed_url = "https://example.com/snap.xml"
    news_service = NewsService(
        provider=FakeNewsFeedProvider(
            {
                feed_url: (
                    "Snap Wire",
                    [
                        RawFeedEntry(
                            source_name="Snap Wire",
                            source_url=feed_url,
                            article_url="https://snap.example.com/before",
                            title="TCS order book grows strongly",
                            summary=None,
                            published_at=cutoff - timedelta(hours=3),
                        ),
                    ],
                )
            }
        )
    )
    await news_service.sync_feeds(db_session, feed_urls=[feed_url], now_utc=cutoff - timedelta(minutes=30))
    await db_session.commit()

    # Freeze snapshot
    builder = SnapshotBuilder()
    snap1 = await builder.build_snapshot(
        db_session,
        competition_id=comp.id,
        trade_date=trade_day,
        cutoff_utc=cutoff,
        symbols=["TCS.NS"],
        lookback_hours=72,
    )
    await db_session.commit()

    assert len(snap1.snapshot_hash) == 64
    assert snap1.symbols_count == 1
    assert snap1.news_count == 1
    assert snap1.assets[0].close_price != Decimal("9999.0000")

    # Add a new article AFTER snapshot creation
    late_service = NewsService(
        provider=FakeNewsFeedProvider(
            {
                feed_url: (
                    "Snap Wire",
                    [
                        RawFeedEntry(
                            source_name="Snap Wire",
                            source_url=feed_url,
                            article_url="https://snap.example.com/after",
                            title="TCS late breaking headline",
                            summary=None,
                            published_at=cutoff - timedelta(minutes=10),
                        ),
                    ],
                )
            }
        )
    )
    await late_service.sync_feeds(db_session, feed_urls=[feed_url], now_utc=cutoff + timedelta(minutes=15))
    await db_session.commit()

    # Re-requesting the same (competition_id, trade_date, cutoff_utc) returns the EXACT SAME immutable snapshot
    snap2 = await analysis_controller.create_snapshot(
        db_session,
        payload=SnapshotCreateRequest(
            competition_id=comp.id,
            trade_date=trade_day,
            cutoff_utc=cutoff,
            symbols=["TCS.NS"],
            lookback_hours=72,
        ),
    )
    assert snap2.id == snap1.id
    assert snap2.snapshot_hash == snap1.snapshot_hash
    assert snap2.news_count == 1  # late article did NOT leak in!

    # Human & AI both see identical pinned news via controller
    pinned_news, pinned_total = await analysis_controller.list_snapshot_news(db_session, snapshot_id=snap1.id)
    assert pinned_total == 1
    assert pinned_news[0].article_url == "https://snap.example.com/before"
