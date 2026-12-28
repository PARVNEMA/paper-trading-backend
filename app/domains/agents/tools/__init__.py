"""AI tools for the agents domain (framework-agnostic)."""

from app.domains.agents.tools.web_search import (
    DuckDuckGoWebSearchProvider,
    StockNewsWebSearchTool,
    WebSearchProvider,
    WebSearchResult,
    build_domain_scoped_query,
    is_trusted_domain,
)

__all__ = [
    "DuckDuckGoWebSearchProvider",
    "StockNewsWebSearchTool",
    "WebSearchProvider",
    "WebSearchResult",
    "build_domain_scoped_query",
    "is_trusted_domain",
]
