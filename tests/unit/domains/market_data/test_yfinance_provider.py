"""Unit tests for YFinanceProvider (batching, retry backoff, circuit breaker)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pandas as pd
import pytest

from app.domains.market_data.providers.yfinance_provider import YFinanceProvider


def _single_symbol_df() -> pd.DataFrame:
    idx = pd.to_datetime(["2026-12-23", "2026-12-24"])
    return pd.DataFrame(
        {
            "Open": [100.0, 102.0],
            "High": [105.0, 106.0],
            "Low": [99.0, 101.0],
            "Close": [104.0, 105.0],
            "Adj Close": [104.0, 105.0],
            "Volume": [1000, 1200],
            "Dividends": [0.0, 0.0],
            "Stock Splits": [0.0, 0.0],
        },
        index=idx,
    )


def _multi_symbol_df(symbols: list[str]) -> pd.DataFrame:
    idx = pd.to_datetime(["2026-12-23", "2026-12-24"])
    cols = []
    data = {}
    for sym in symbols:
        for field, values in [
            ("Open", [100.0, 101.0]),
            ("High", [104.0, 105.0]),
            ("Low", [99.0, 100.0]),
            ("Close", [103.0, 104.0]),
            ("Adj Close", [103.0, 104.0]),
            ("Volume", [500, 600]),
            ("Dividends", [0.0, 0.0]),
            ("Stock Splits", [0.0, 0.0]),
        ]:
            cols.append((sym, field))
            data[(sym, field)] = values
    df = pd.DataFrame(data, index=idx)
    df.columns = pd.MultiIndex.from_tuples(cols)
    return df


@pytest.mark.asyncio
async def test_batch_download_parses_multiindex_frames() -> None:
    provider = YFinanceProvider(batch_size=2, max_retries=2, base_backoff_seconds=0.0)
    symbols = ["TCS.NS", "INFY.NS", "RELIANCE.NS"]

    def fake_download(batch: list[str], _start: date, _end_exclusive: date) -> pd.DataFrame:
        if len(batch) == 1:
            return _single_symbol_df()
        return _multi_symbol_df(batch)

    with patch("app.domains.market_data.providers.yfinance_provider._sync_yf_download", side_effect=fake_download):
        result = await provider.get_daily_history(symbols, date(2026, 12, 20), date(2026, 12, 24))

    assert len(result["TCS.NS"]) == 2
    assert len(result["INFY.NS"]) == 2
    assert len(result["RELIANCE.NS"]) == 2
    assert result["TCS.NS"][-1].close_price == Decimal("104.0000")


@pytest.mark.asyncio
async def test_retry_backoff_then_circuit_breaker_opens() -> None:
    provider = YFinanceProvider(
        batch_size=10,
        max_retries=2,
        base_backoff_seconds=0.0,
        circuit_breaker_threshold=2,
    )

    with patch(
        "app.domains.market_data.providers.yfinance_provider._sync_yf_download",
        side_effect=RuntimeError("429 Too Many Requests"),
    ) as mock_dl:
        first = await provider.get_daily_history(["TCS.NS"], date(2026, 12, 20), date(2026, 12, 24))
        assert first == {"TCS.NS": []}
        assert provider.get_failure_count("TCS.NS") == 1
        assert provider.is_circuit_open("TCS.NS") is False

        second = await provider.get_daily_history(["TCS.NS"], date(2026, 12, 20), date(2026, 12, 24))
        assert second == {"TCS.NS": []}
        assert provider.is_circuit_open("TCS.NS") is True
        calls_before = mock_dl.call_count

        # Once circuit is open, provider skips download call
        third = await provider.get_daily_history(["TCS.NS"], date(2026, 12, 20), date(2026, 12, 24))
        assert third == {"TCS.NS": []}
        assert mock_dl.call_count == calls_before

        provider.reset_circuit("TCS.NS")
        assert provider.is_circuit_open("TCS.NS") is False


@pytest.mark.asyncio
async def test_get_latest_quotes_computes_change_pct() -> None:
    provider = YFinanceProvider(max_retries=1, base_backoff_seconds=0.0)
    with patch(
        "app.domains.market_data.providers.yfinance_provider._sync_yf_download",
        return_value=_single_symbol_df(),
    ):
        quotes = await provider.get_latest_quotes(["TCS.NS"])

    q = quotes["TCS.NS"]
    assert q.price == Decimal("105.0000")
    assert q.previous_close == Decimal("104.0000")
    assert q.change_pct == Decimal("0.96")
