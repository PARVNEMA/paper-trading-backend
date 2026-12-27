"""SQLAlchemy models package.

Every ORM model (including domain models under ``app/domains/``) MUST be
imported and re-exported here so ``alembic/env.py`` and test fixtures
discover all tables via ``Base.metadata``.
"""

from app.domains.agents.models import (  # noqa: F401
    AgentCallLog,
    AgentCandidateDecision,
    AgentRun,
    LLMResponseCache,
)
from app.domains.analysis.models import (  # noqa: F401
    SnapshotAssetState,
    SnapshotNewsItem,
)
from app.domains.competitions.models import Competition  # noqa: F401
from app.domains.market_data.models import (  # noqa: F401
    MarketCalendarDay,
    MarketCandle,
    MarketSnapshot,
    Nifty50Quote,
    Stock,
    UniverseConstituent,
)
from app.domains.news.models import (  # noqa: F401
    NewsEntityLink,
    NewsItem,
)
from app.domains.system_events.models import SystemEvent  # noqa: F401
from app.domains.trading.models import (  # noqa: F401
    Order,
    OrderFill,
    Portfolio,
    PortfolioCashLedger,
    PortfolioSnapshot,
    Position,
    RiskCheck,
    Trade,
    TradingDecision,
)
from app.models.user import User  # noqa: F401

__all__ = [
    "AgentCallLog",
    "AgentCandidateDecision",
    "AgentRun",
    "Competition",
    "LLMResponseCache",
    "MarketCalendarDay",
    "MarketCandle",
    "MarketSnapshot",
    "Nifty50Quote",
    "NewsEntityLink",
    "NewsItem",
    "Order",
    "OrderFill",
    "Portfolio",
    "PortfolioCashLedger",
    "PortfolioSnapshot",
    "Position",
    "RiskCheck",
    "SnapshotAssetState",
    "SnapshotNewsItem",
    "Stock",
    "SystemEvent",
    "Trade",
    "TradingDecision",
    "UniverseConstituent",
    "User",
]
