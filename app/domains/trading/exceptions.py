"""Domain-specific exceptions for the trading domain."""

from __future__ import annotations

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
    ValidationException,
)


class PortfolioNotFoundException(NotFoundException):
    """Raised when a portfolio cannot be found."""

    def __init__(self, detail: str = "Portfolio not found") -> None:
        super().__init__(detail=detail, error_code="PORTFOLIO_NOT_FOUND")


class OrderNotFoundException(NotFoundException):
    """Raised when an order cannot be found."""

    def __init__(self, detail: str = "Order not found") -> None:
        super().__init__(detail=detail, error_code="ORDER_NOT_FOUND")


class DecisionNotFoundException(NotFoundException):
    """Raised when a decision cannot be found."""

    def __init__(self, detail: str = "Decision not found") -> None:
        super().__init__(detail=detail, error_code="DECISION_NOT_FOUND")


class RiskCheckRejectedException(ValidationException):
    """Raised when a proposed order violates deterministic risk rules."""

    def __init__(self, detail: str = "Order rejected by risk validator") -> None:
        super().__init__(detail=detail, error_code="RISK_REJECTED")


class DeadlinePassedException(ConflictException):
    """Raised when a submission is attempted after the 09:00 IST deadline."""

    def __init__(self, detail: str = "Submission deadline (09:00 IST) has passed") -> None:
        super().__init__(detail=detail, error_code="DEADLINE_PASSED")


class InvalidOrderStateException(ConflictException):
    """Raised when an operation is invalid for the order's current state."""

    def __init__(self, detail: str = "Invalid order state for this operation") -> None:
        super().__init__(detail=detail, error_code="INVALID_ORDER_STATE")


class InsufficientCashException(BadRequestException):
    """Raised when a portfolio lacks cash to settle a debit."""

    def __init__(self, detail: str = "Insufficient available cash") -> None:
        super().__init__(detail=detail, error_code="INSUFFICIENT_CASH")


class LedgerReconciliationException(ConflictException):
    """Raised when cached cash disagrees with the append-only ledger sum."""

    def __init__(self, detail: str = "Portfolio cash ledger reconciliation failed") -> None:
        super().__init__(detail=detail, error_code="LEDGER_MISMATCH")
