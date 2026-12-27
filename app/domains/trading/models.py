"""SQLAlchemy ORM models for the trading domain.

Covers:
- ``Portfolio`` — isolated HUMAN, AI, or BENCHMARK portfolio per competition
- ``PortfolioCashLedger`` — immutable append-only cash ledger entries
- ``TradingDecision`` — human/AI/benchmark decisions with 09:00 IST deadline tracking
- ``Order`` — paper orders (market next-session-open or limit)
- ``OrderFill`` — executed fill records with slippage and fee breakdown
- ``Position`` — open/closed equity positions per portfolio and symbol
- ``Trade`` — closed round-trip trades with realized P&L
- ``RiskCheck`` — deterministic risk validation audit trail
- ``PortfolioSnapshot`` — daily mark-to-market equity snapshots
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class PortfolioOwnerType(StrEnum):
    """Competitor portfolio types within a competition."""

    HUMAN = "HUMAN"
    AI = "AI"
    BENCHMARK = "BENCHMARK"


class LedgerEntryType(StrEnum):
    """Immutable cash ledger movement types."""

    INITIAL_DEPOSIT = "INITIAL_DEPOSIT"
    BUY_DEBIT = "BUY_DEBIT"
    SELL_CREDIT = "SELL_CREDIT"
    CHARGE_DEBIT = "CHARGE_DEBIT"
    DIVIDEND_CREDIT = "DIVIDEND_CREDIT"


class OrderSide(StrEnum):
    """Direction of an order."""

    BUY = "BUY"
    SELL = "SELL"


class OrderType(StrEnum):
    """Execution instruction type."""

    MARKET_NEXT_OPEN = "MARKET_NEXT_OPEN"
    LIMIT = "LIMIT"


class OrderStatus(StrEnum):
    """Lifecycle status for a paper order."""

    PENDING = "PENDING"
    PENDING_DATA = "PENDING_DATA"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    REJECTED = "REJECTED"


class DecisionAction(StrEnum):
    """High-level decision action submitted by Human, AI, or Benchmark."""

    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"
    NO_TRADE = "NO_TRADE"


class DecisionStatus(StrEnum):
    """Status of a submitted trading decision."""

    SUBMITTED = "SUBMITTED"
    SEALED = "SEALED"
    REVEALED = "REVEALED"
    LATE_NO_TRADE = "LATE_NO_TRADE"
    REJECTED = "REJECTED"


class PositionStatus(StrEnum):
    """Lifecycle state of a position."""

    OPEN = "OPEN"
    CLOSED = "CLOSED"


class Portfolio(TimestampMixin, Base):
    """Isolated virtual portfolio scoped to a competition."""

    __tablename__ = "portfolios"
    __table_args__ = (UniqueConstraint("competition_id", "owner_type", name="uq_portfolios_competition_owner_type"),)

    competition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("competitions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    starting_capital: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    current_cash: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    is_risk_exempt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")


class PortfolioCashLedger(TimestampMixin, Base):
    """Immutable append-only ledger entry recording every cash movement.

    Positive ``amount`` increases cash; negative ``amount`` decreases cash.
    Never update or delete rows in this table.
    """

    __tablename__ = "portfolio_cash_ledger"
    __table_args__ = (Index("ix_cash_ledger_portfolio_date", "portfolio_id", "entry_date"),)

    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("portfolios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    reference_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    reference_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class TradingDecision(TimestampMixin, Base):
    """Submitted decision from HUMAN, AI, or BENCHMARK with deadline enforcement."""

    __tablename__ = "trading_decisions"
    __table_args__ = (
        Index("ix_decisions_competition_exec_date", "competition_id", "execution_date"),
        Index("ix_decisions_portfolio_exec_date", "portfolio_id", "execution_date"),
    )

    competition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("competitions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("portfolios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner_type: Mapped[str] = mapped_column(String(20), nullable=False)
    symbol: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    decision_date: Mapped[date] = mapped_column(Date, nullable=False)
    execution_date: Mapped[date] = mapped_column(Date, nullable=False)
    submitted_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    deadline_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default=DecisionStatus.SUBMITTED.value)
    order_type: Mapped[str] = mapped_column(String(24), nullable=False, default=OrderType.MARKET_NEXT_OPEN.value)
    limit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    stop_loss: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    target_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    thesis: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    market_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("market_snapshots.id", ondelete="SET NULL"),
        nullable=True,
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class Order(TimestampMixin, Base):
    """Paper trading order queued for next-session execution."""

    __tablename__ = "orders"
    __table_args__ = (
        Index("ix_orders_portfolio_status", "portfolio_id", "status"),
        Index("ix_orders_exec_date_status", "execution_date", "status"),
    )

    competition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("competitions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("portfolios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    decision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("trading_decisions.id", ondelete="SET NULL"),
        nullable=True,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    order_type: Mapped[str] = mapped_column(String(24), nullable=False, default=OrderType.MARKET_NEXT_OPEN.value)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    limit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    stop_loss: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    target_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    decision_date: Mapped[date] = mapped_column(Date, nullable=False)
    execution_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=OrderStatus.PENDING.value, index=True)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)


class OrderFill(TimestampMixin, Base):
    """Executed fill record for a paper order."""

    __tablename__ = "order_fills"

    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("portfolios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    fill_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    slippage_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    fee_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    gross_value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    net_cash_impact: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    fill_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    fill_reason: Mapped[str] = mapped_column(String(40), nullable=False, default="NEXT_SESSION_OPEN")


class Position(TimestampMixin, Base):
    """Equity position held within a portfolio."""

    __tablename__ = "positions"
    __table_args__ = (Index("ix_positions_portfolio_symbol_status", "portfolio_id", "symbol", "status"),)

    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("portfolios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    avg_entry_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    stop_loss: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    target_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    entry_charges: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    last_mark_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=PositionStatus.OPEN.value, index=True)
    closed_at_date: Mapped[date | None] = mapped_column(Date, nullable=True)


class Trade(TimestampMixin, Base):
    """Closed round-trip trade with realized P&L."""

    __tablename__ = "trades"
    __table_args__ = (Index("ix_trades_portfolio_exit_date", "portfolio_id", "exit_date"),)

    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("portfolios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    position_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("positions.id", ondelete="SET NULL"),
        nullable=True,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    exit_date: Mapped[date] = mapped_column(Date, nullable=False)
    entry_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    exit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    gross_pnl: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    total_charges: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    net_pnl: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    exit_reason: Mapped[str] = mapped_column(String(40), nullable=False)


class RiskCheck(TimestampMixin, Base):
    """Deterministic risk validator audit record."""

    __tablename__ = "risk_checks"

    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("portfolios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL"),
        nullable=True,
    )
    decision_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("trading_decisions.id", ondelete="SET NULL"),
        nullable=True,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    requested_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    approved_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    checks_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class PortfolioSnapshot(TimestampMixin, Base):
    """Daily mark-to-market snapshot of a portfolio."""

    __tablename__ = "portfolio_snapshots"
    __table_args__ = (UniqueConstraint("portfolio_id", "snapshot_date", name="uq_portfolio_snapshots_portfolio_date"),)

    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("portfolios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    cash_balance: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    positions_value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    total_equity: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    unrealized_pnl: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    realized_pnl: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    daily_pnl: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    daily_return_pct: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False, default=Decimal("0.0000"))
    drawdown_pct: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False, default=Decimal("0.0000"))
    open_positions_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
