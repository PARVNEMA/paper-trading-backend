"""Domain exceptions for market_data."""

from __future__ import annotations

from app.core.exceptions import AppException, NotFoundException


class StockNotFoundException(NotFoundException):
    """Raised when a requested stock symbol does not exist."""

    def __init__(self, symbol: str) -> None:
        super().__init__(
            detail=f"Stock '{symbol}' not found",
            error_code="STOCK_NOT_FOUND",
        )


class MarketDataUnavailableException(AppException):
    """Raised when market data provider cannot serve requested data."""

    def __init__(self, detail: str = "Market data temporarily unavailable") -> None:
        super().__init__(
            status_code=503,
            detail=detail,
            error_code="MARKET_DATA_UNAVAILABLE",
        )
