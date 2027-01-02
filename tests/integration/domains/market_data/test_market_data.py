"""Integration tests for /api/v1/market endpoints with mocked provider."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from httpx import AsyncClient

from app.domains.market_data.controller import market_data_controller
from app.domains.market_data.providers.base import CandleData, QuoteData


class FakeMarketDataProvider:
    """Deterministic fake provider making zero network calls."""

    provider_name = "fake_yfinance"

    def __init__(self, *, fail_symbols: set[str] | None = None, inject_invalid: bool = False) -> None:
        self.fail_symbols = fail_symbols or set()
        self.inject_invalid = inject_invalid
        self.quote_calls = 0

    async def get_daily_history(
        self,
        symbols: list[str],
        start: date,
        end: date,
    ) -> dict[str, list[CandleData]]:
        out: dict[str, list[CandleData]] = {}
        for symbol in symbols:
            if symbol in self.fail_symbols:
                out[symbol] = []
                continue
            candles: list[CandleData] = []
            for i in range(60):
                d = date(2026, 9, 1) + timedelta(days=i)
                base = Decimal("1000") + Decimal(i * 5)
                candles.append(
                    CandleData(
                        symbol=symbol,
                        candle_date=d,
                        open_price=base,
                        high_price=base + Decimal("10"),
                        low_price=base - Decimal("5"),
                        close_price=base + Decimal("6"),
                        adj_close=base + Decimal("6"),
                        volume=50000 + i * 100,
                        provider=self.provider_name,
                    )
                )
            if self.inject_invalid and symbol == "TCS.NS":
                candles.append(
                    CandleData(
                        symbol=symbol,
                        candle_date=date(2026, 11, 5),
                        open_price=Decimal("1300"),
                        high_price=Decimal("1200"),  # invalid: high < open
                        low_price=Decimal("1190"),
                        close_price=Decimal("1250"),
                        adj_close=Decimal("1250"),
                        volume=1000,
                        provider=self.provider_name,
                    )
                )
            out[symbol] = candles
        return out

    async def get_benchmark_history(self, symbol: str, start: date, end: date) -> list[CandleData]:
        data = await self.get_daily_history([symbol], start, end)
        return data.get(symbol, [])

    async def get_latest_quotes(self, symbols: list[str]) -> dict[str, QuoteData]:
        self.quote_calls += 1
        now = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)
        price = Decimal("1300.00") if self.quote_calls == 1 else Decimal("1350.00")
        return {
            sym: QuoteData(
                symbol=sym,
                price=price,
                previous_close=Decimal("1280.00"),
                change_pct=Decimal("1.56"),
                volume=55000,
                as_of=now,
            )
            for sym in symbols
        }


@pytest.mark.asyncio
async def test_market_seed_sync_serve_and_indicators(
    client: AsyncClient,
    authenticated_client: AsyncClient,
) -> None:
    original_provider = market_data_controller.service.provider
    market_data_controller.service.provider = FakeMarketDataProvider(inject_invalid=True)
    try:
        # Before seeding -> PENDING_DATA warning
        status_before = await client.get("/api/v1/market/status")
        assert status_before.status_code == 200
        assert status_before.json()["success"] is True
        assert status_before.json()["data"]["overall_status"] == "PENDING_DATA"

        # Seed benchmark, index & calendar (idempotent, lean on-demand mode)
        seed_resp = await authenticated_client.post("/api/v1/market/seed-universe")
        assert seed_resp.status_code == 200
        assert seed_resp.json()["data"]["stocks_created"] == 2  # NIFTYBEES.NS + ^NSEI
        assert seed_resp.json()["data"]["constituents_created"] == 0
        assert seed_resp.json()["data"]["calendar_days_created"] == 15

        seed_again = await authenticated_client.post("/api/v1/market/seed-universe")
        assert seed_again.status_code == 200
        assert seed_again.json()["data"]["stocks_created"] == 0
        assert seed_again.json()["data"]["stocks_existing"] == 2

        # Search untracked stock -> returns in-memory catalog preview without writing to DB
        untracked_resp = await client.get("/api/v1/market/stocks?search=INFY")
        assert untracked_resp.status_code == 200
        untracked_body = untracked_resp.json()
        assert untracked_body["meta"]["total"] == 1
        assert untracked_body["data"][0]["symbol"] == "INFY.NS"
        assert untracked_body["data"][0]["is_tracked"] is False
        assert untracked_body["data"][0]["id"] is None

        # Ensure TCS.NS is tracked and synced alongside benchmark + index
        sync_resp = await authenticated_client.post(
            "/api/v1/market/sync",
            json={"symbols": ["TCS.NS", "NIFTYBEES.NS", "^NSEI"]},
        )
        assert sync_resp.status_code == 200
        sync_data = sync_resp.json()["data"]
        assert sync_data["synced_symbols"] == 3
        assert sync_data["candles_rejected"] == 1  # invalid TCS candle rejected
        assert sync_data["candles_upserted"] == 180

        # List stocks with search filter
        stocks_resp = await client.get("/api/v1/market/stocks?search=TCS")
        assert stocks_resp.status_code == 200
        stocks_body = stocks_resp.json()
        assert stocks_body["success"] is True
        assert stocks_body["meta"]["total"] == 1
        assert stocks_body["meta"]["page"] == 1
        assert stocks_body["meta"]["total_pages"] == 1
        assert stocks_body["data"][0]["data_status"] == "FRESH"

        # Candles endpoint
        candles_resp = await client.get("/api/v1/market/stocks/TCS.NS/candles?limit=10")
        assert candles_resp.status_code == 200
        assert candles_resp.json()["data"]["total"] == 10

        # Indicators endpoint
        ind_resp = await client.get("/api/v1/market/stocks/TCS.NS/indicators")
        assert ind_resp.status_code == 200
        ind = ind_resp.json()["data"]
        assert ind["candles_count"] == 60
        assert ind["ema_20"] is not None
        assert ind["ema_50"] is not None
        assert ind["rsi_14"] is not None
        assert ind["atr_14"] is not None

        # Benchmark endpoint
        bench_resp = await client.get("/api/v1/market/benchmark?limit=20")
        assert bench_resp.status_code == 200
        bench = bench_resp.json()["data"]
        assert bench["benchmark_symbol"] == "NIFTYBEES.NS"
        assert bench["context_index_symbol"] == "^NSEI"
        assert len(bench["benchmark_candles"]) == 20
        assert bench["benchmark_indicators"] is not None
        assert bench["context_indicators"] is not None

        # Quotes endpoint
        quotes_resp = await client.get("/api/v1/market/quotes?symbols=TCS.NS,NIFTYBEES.NS")
        assert quotes_resp.status_code == 200
        assert len(quotes_resp.json()["data"]["items"]) == 2

        # Calendar endpoint
        cal_resp = await client.get("/api/v1/market/calendar?holidays_only=true")
        assert cal_resp.status_code == 200
        cal_body = cal_resp.json()
        assert cal_body["success"] is True
        assert cal_body["meta"]["total"] == 15
        assert len(cal_body["data"]) == 15
        assert cal_body["meta"]["total_pages"] == 1
        assert cal_body["meta"]["has_next"] is False

        # Freshness status
        status_after = await client.get("/api/v1/market/status")
        assert status_after.status_code == 200
        assert status_after.json()["data"]["overall_status"] == "FRESH"
        assert status_after.json()["data"]["fresh_stocks"] == 3

        # Unknown symbol -> 404
        not_found = await client.get("/api/v1/market/stocks/UNKNOWN.NS")
        assert not_found.status_code == 404
        assert not_found.json()["success"] is False
        assert not_found.json()["error"]["code"] == "STOCK_NOT_FOUND"
    finally:
        market_data_controller.service.provider = original_provider


@pytest.mark.asyncio
async def test_market_nifty50_endpoint(
    client: AsyncClient,
    authenticated_client: AsyncClient,
) -> None:
    fake_provider = FakeMarketDataProvider()
    original_provider = market_data_controller.service.provider
    market_data_controller.service.provider = fake_provider
    try:
        await authenticated_client.post("/api/v1/market/sync", json={"symbols": ["TCS.NS"]})

        # First call fetches from provider and stores 50 rows in nifty50_quotes
        resp = await client.get("/api/v1/market/nifty50")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        data = body["data"]
        assert data["total"] == 50
        assert len(data["items"]) == 50
        assert data["effective_from"] == "2026-01-01"
        assert data["warnings"] == []
        assert fake_provider.quote_calls == 1

        by_symbol = {item["symbol"]: item for item in data["items"]}
        assert by_symbol["TCS.NS"]["is_tracked"] is True
        assert Decimal(by_symbol["TCS.NS"]["price"]) == Decimal("1300.00")
        assert by_symbol["TCS.NS"]["company_name"] == "Tata Consultancy Services Limited"
        assert by_symbol["INFY.NS"]["is_tracked"] is False
        assert Decimal(by_symbol["INFY.NS"]["price"]) == Decimal("1300.00")

        # Second call reads from DB without calling provider again
        cached_resp = await client.get("/api/v1/market/nifty50")
        assert cached_resp.status_code == 200
        assert fake_provider.quote_calls == 1
        cached_by_sym = {item["symbol"]: item for item in cached_resp.json()["data"]["items"]}
        assert Decimal(cached_by_sym["INFY.NS"]["price"]) == Decimal("1300.00")

        # refresh=true re-fetches from provider and updates DB cache
        refreshed = await client.get("/api/v1/market/nifty50?refresh=true")
        assert refreshed.status_code == 200
        assert fake_provider.quote_calls == 2
        refreshed_by_sym = {item["symbol"]: item for item in refreshed.json()["data"]["items"]}
        assert Decimal(refreshed_by_sym["INFY.NS"]["price"]) == Decimal("1350.00")

        # Search + include_prices=false
        filtered = await client.get("/api/v1/market/nifty50?search=INFY&include_prices=false")
        assert filtered.status_code == 200
        filtered_data = filtered.json()["data"]
        assert filtered_data["total"] == 1
        assert filtered_data["items"][0]["symbol"] == "INFY.NS"
        assert filtered_data["items"][0]["price"] is None
    finally:
        market_data_controller.service.provider = original_provider


@pytest.mark.asyncio
async def test_market_live_stock_preview_does_not_persist(client: AsyncClient) -> None:
    original_provider = market_data_controller.service.provider
    market_data_controller.service.provider = FakeMarketDataProvider()
    try:
        resp = await client.get("/api/v1/market/stocks/HDFCBANK.NS/live?days=30")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        data = body["data"]
        assert data["symbol"] == "HDFCBANK.NS"
        assert data["company_name"] == "HDFC Bank Limited"
        assert data["latest_price"] is not None
        assert data["change_pct"] is not None
        assert len(data["candles"]) == 60
        assert data["indicators"] is not None
        assert data["indicators"]["rsi_14"] is not None
        assert set(data["period_returns"].keys()) == {"1d", "1w", "1m", "3m", "6m", "12m"}
        assert "1D=" in data["period_returns_summary"]

        # Confirm zero DB writes happened
        db_check = await client.get("/api/v1/market/stocks/HDFCBANK.NS")
        assert db_check.status_code == 404
    finally:
        market_data_controller.service.provider = original_provider


@pytest.mark.asyncio
async def test_market_live_stock_preview_uses_weekly_and_daily_history(client: AsyncClient) -> None:
    from datetime import date, timedelta

    from app.domains.market_data.providers.base import CandleData

    class _WeeklyDailyFakeProvider:
        provider_name = "fake-yf"

        def __init__(self) -> None:
            self.intervals: list[str] = []

        async def get_history(
            self,
            symbols: list[str],
            start: date,
            end: date,
            *,
            interval: str = "1d",
        ) -> dict[str, list[CandleData]]:
            self.intervals.append(interval)
            sym = symbols[0]
            if interval == "1wk":
                return {
                    sym: [
                        CandleData(
                            symbol=sym,
                            candle_date=end - timedelta(days=days_ago),
                            open_price=price,
                            high_price=price + Decimal("5"),
                            low_price=price - Decimal("5"),
                            close_price=price,
                            adj_close=price,
                            volume=100_000,
                            interval="1wk",
                        )
                        for days_ago, price in (
                            (370, Decimal("100.00")),
                            (185, Decimal("110.00")),
                            (95, Decimal("120.00")),
                            (32, Decimal("130.00")),
                            (8, Decimal("140.00")),
                        )
                    ]
                }
            return {
                sym: [
                    CandleData(
                        symbol=sym,
                        candle_date=end - timedelta(days=1),
                        open_price=Decimal("145.00"),
                        high_price=Decimal("148.00"),
                        low_price=Decimal("144.00"),
                        close_price=Decimal("145.00"),
                        adj_close=Decimal("145.00"),
                        volume=120_000,
                        interval="1d",
                    ),
                    CandleData(
                        symbol=sym,
                        candle_date=end,
                        open_price=Decimal("150.00"),
                        high_price=Decimal("152.00"),
                        low_price=Decimal("149.00"),
                        close_price=Decimal("150.00"),
                        adj_close=Decimal("150.00"),
                        volume=150_000,
                        interval="1d",
                    ),
                ]
            }

    fake = _WeeklyDailyFakeProvider()
    original_provider = market_data_controller.service.provider
    market_data_controller.service.provider = fake  # type: ignore[assignment]
    try:
        resp = await client.get("/api/v1/market/stocks/ETERNAL.NS/live")
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert set(fake.intervals) == {"1wk", "1d"}
        assert data["symbol"] == "ETERNAL.NS"
        assert data["latest_price"] == "150.00"
        assert data["period_returns"]["1d"]["change"] == "5.00"
        assert data["period_returns"]["12m"]["change"] == "50.00"
        assert "1D=+5.00" in data["period_returns_summary"]
        assert "12M=+50.00 (+50.00%)" in data["period_returns_summary"]
        # Default days=30 returns week-wise candles within the last 30 days (days_ago=8).
        assert len(data["candles"]) == 1

        # Wider window (days=90) includes more weekly candles (days_ago=32 and 8).
        resp_90 = await client.get("/api/v1/market/stocks/ETERNAL.NS/live?days=90")
        assert resp_90.status_code == 200
        assert len(resp_90.json()["data"]["candles"]) == 2

        # Short window (days<=14) falls back to daily candles for chart granularity.
        resp_7 = await client.get("/api/v1/market/stocks/ETERNAL.NS/live?days=7")
        assert resp_7.status_code == 200
        assert len(resp_7.json()["data"]["candles"]) == 2
    finally:
        market_data_controller.service.provider = original_provider


@pytest.mark.asyncio
async def test_market_sync_unauthenticated_returns_401(client: AsyncClient) -> None:
    resp = await client.post("/api/v1/market/sync", json={})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_market_stocks_search_includes_top_100_catalog(client: AsyncClient) -> None:
    from app.domains.market_data.universe import NIFTY100_SEED

    symbols = [s.symbol for s in NIFTY100_SEED]
    assert len(symbols) == 100
    assert len(set(symbols)) == 100

    eternal_resp = await client.get("/api/v1/market/stocks?search=eternal")
    assert eternal_resp.status_code == 200
    eternal_items = eternal_resp.json()["data"]
    assert any(item["symbol"] == "ETERNAL.NS" and item["is_tracked"] is False for item in eternal_items)

    zomato_resp = await client.get("/api/v1/market/stocks?search=zomato")
    assert zomato_resp.status_code == 200
    zomato_items = zomato_resp.json()["data"]
    assert any(item["symbol"] == "ETERNAL.NS" and item["company_name"] == "Eternal Limited" for item in zomato_items)


@pytest.mark.asyncio
async def test_market_cron_sync_auth_and_execution(
    client: AsyncClient,
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core import config as config_module

    fake_provider = FakeMarketDataProvider()
    original_provider = market_data_controller.service.provider
    market_data_controller.service.provider = fake_provider
    try:
        # Unconfigured CRON_SECRET returns 503
        monkeypatch.setattr(config_module.get_settings(), "CRON_SECRET", "")
        resp_unconfigured = await client.get("/api/v1/market/cron/sync?slot=morning")
        assert resp_unconfigured.status_code == 503
        assert resp_unconfigured.json()["error"]["code"] == "CRON_SECRET_NOT_CONFIGURED"

        # Configured secret rejects missing/wrong bearer token
        monkeypatch.setattr(config_module.get_settings(), "CRON_SECRET", "test-cron-secret")
        resp_missing = await client.get("/api/v1/market/cron/sync?slot=morning")
        assert resp_missing.status_code == 401
        assert resp_missing.json()["error"]["code"] == "INVALID_CRON_SECRET"

        resp_wrong = await client.get(
            "/api/v1/market/cron/sync?slot=morning",
            headers={"Authorization": "Bearer wrong-secret"},
        )
        assert resp_wrong.status_code == 401

        # Seed a tracked stock so candles_sync covers tracked + benchmark + index
        await authenticated_client.post("/api/v1/market/sync", json={"symbols": ["TCS.NS"]})

        # Valid cron request refreshes all 50 NIFTY 50 quotes and syncs tracked stock candles
        resp_ok = await client.get(
            "/api/v1/market/cron/sync?slot=morning&lookback_days=200",
            headers={"Authorization": "Bearer test-cron-secret"},
        )
        assert resp_ok.status_code == 200
        body = resp_ok.json()
        assert body["success"] is True
        data = body["data"]
        assert data["slot"] == "morning"
        assert data["nifty50_total"] == 50
        assert data["nifty50_refreshed"] == 50
        assert data["nifty50_warnings"] == []
        assert data["candles_sync"]["synced_symbols"] >= 1
        assert fake_provider.quote_calls == 1
    finally:
        market_data_controller.service.provider = original_provider
