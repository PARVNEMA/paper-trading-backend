"""Web search tool restricted to configured trusted stock news domains.

Framework-agnostic: contains no ``fastapi`` imports.
Returns sanitized, deterministic-ID search snippets so LLM debate nodes can
read live market news without storing articles in the database.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import feedparser
import httpx
from pydantic import BaseModel, Field

from app.core.config import Settings, get_settings
from app.domains.agents.nodes.sanitize import sanitize_untrusted_text

if TYPE_CHECKING:
    from collections.abc import Sequence

logger = logging.getLogger(__name__)

_DDG_HTML_URL = "https://html.duckduckgo.com/html/"
_GOOGLE_NEWS_RSS_URL = "https://news.google.com/rss/search"
_RESULT_BLOCK_RE = re.compile(
    r'<a[^>]+class="result__a"[^>]+href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>'
    r'(?:.*?<a[^>]+class="result__snippet"[^>]*>(?P<snippet>.*?)</a>)?',
    re.IGNORECASE | re.DOTALL,
)
_USER_AGENT = "Mozilla/5.0 (compatible; AgenticTradingBot/1.0; +https://localhost)"


class WebSearchResult(BaseModel):
    """Sanitized search result item from a trusted stock news domain."""

    id: str = Field(..., description="Deterministic short SHA-256 ID derived from the result URL.")
    title: str = Field(..., description="Sanitized article headline.")
    url: str = Field(..., description="Article URL from a trusted stock news domain.")
    domain: str = Field(..., description="Normalized hostname of the article URL.")
    source_name: str = Field(..., description="Human-readable source label.")
    snippet: str = Field(default="", description="Sanitized search snippet.")


class WebSearchProvider(Protocol):
    """Protocol implemented by live HTTP search providers and test fakes."""

    async def search(
        self,
        *,
        query: str,
        max_results: int,
        timeout_seconds: float,
    ) -> list[dict[str, str]]: ...


def normalize_domain(raw: str) -> str:
    """Normalize a configured domain or hostname for suffix comparison."""
    host = raw.strip().lower()
    if host.startswith(("http://", "https://")):
        host = urlparse(host).netloc.lower()
    host = host.split(":", 1)[0].strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def extract_domain(url: str) -> str:
    """Extract normalized hostname from a URL, returning empty string if invalid."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"}:
        return ""
    return normalize_domain(parsed.netloc)


def is_trusted_domain(url: str, trusted_domains: Sequence[str]) -> bool:
    """Return True when ``url`` belongs to any domain (or subdomain) in ``trusted_domains``."""
    host = extract_domain(url)
    if not host:
        return False
    for raw_domain in trusted_domains:
        allowed = normalize_domain(raw_domain)
        if not allowed:
            continue
        if host == allowed or host.endswith(f".{allowed}"):
            return True
    return False


def build_domain_scoped_query(query: str, trusted_domains: Sequence[str]) -> str:
    """Append a ``site:`` OR filter for all configured trusted domains."""
    cleaned_query = sanitize_untrusted_text(query, max_len=200)
    normalized = [normalize_domain(d) for d in trusted_domains if normalize_domain(d)]
    if not normalized:
        return cleaned_query
    site_clause = " OR ".join(f"site:{domain}" for domain in normalized)
    return f"{cleaned_query} ({site_clause})".strip()


def compute_result_id(url: str) -> str:
    """Compute a deterministic short citation ID from a result URL."""
    digest = hashlib.sha256(url.strip().encode("utf-8")).hexdigest()
    return f"web-{digest[:12]}"


def _unwrap_ddg_redirect(href: str) -> str:
    """Extract the real target URL from DuckDuckGo's ``/l/?uddg=...`` redirect links."""
    unescaped = html.unescape(href.strip())
    if unescaped.startswith("//"):
        unescaped = f"https:{unescaped}"
    parsed = urlparse(unescaped)
    if "duckduckgo.com" in parsed.netloc.lower() and parsed.path.startswith("/l/"):
        uddg = parse_qs(parsed.query).get("uddg")
        if uddg:
            return unquote(uddg[0])
    return unescaped


def parse_duckduckgo_html(raw_html: str, *, max_results: int) -> list[dict[str, str]]:
    """Parse DuckDuckGo HTML search results into raw title/url/snippet dicts."""
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for match in _RESULT_BLOCK_RE.finditer(raw_html):
        url = _unwrap_ddg_redirect(match.group("href"))
        if not url or url in seen_urls or not url.startswith(("http://", "https://")):
            continue
        seen_urls.add(url)
        title = html.unescape(match.group("title") or "")
        snippet = html.unescape(match.group("snippet") or "")
        results.append({"title": title, "url": url, "snippet": snippet})
        if len(results) >= max_results:
            break
    return results


class DuckDuckGoWebSearchProvider:
    """Async DuckDuckGo HTML search provider requiring no API key."""

    async def search(
        self,
        *,
        query: str,
        max_results: int,
        timeout_seconds: float,
    ) -> list[dict[str, str]]:
        headers = {"User-Agent": _USER_AGENT}
        async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=True, headers=headers) as client:
            response = await client.post(_DDG_HTML_URL, data={"q": query})
            response.raise_for_status()
            return parse_duckduckgo_html(response.text, max_results=max_results)


def parse_google_news_rss(raw_xml: str, *, max_results: int) -> list[dict[str, str]]:
    """Parse Google News RSS XML into raw title/url/snippet/source_url dicts."""
    parsed = feedparser.parse(raw_xml)
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for entry in parsed.entries:
        url = str(entry.get("link") or "").strip()
        title = str(entry.get("title") or "").strip()
        if not url or not title or url in seen_urls:
            continue
        seen_urls.add(url)
        source_obj = entry.get("source")
        source_url = ""
        source_title = ""
        if isinstance(source_obj, dict):
            source_url = str(source_obj.get("href") or "").strip()
            source_title = str(source_obj.get("title") or "").strip()
        summary = str(entry.get("summary") or "").strip()
        published = str(entry.get("published") or "").strip()
        results.append(
            {
                "title": title,
                "url": url,
                "snippet": summary,
                "source_url": source_url,
                "source_name": source_title,
                "published_at": published,
            }
        )
        if len(results) >= max_results:
            break
    return results


class GoogleNewsRSSSearchProvider:
    """Async Google News India RSS search provider (structured XML, no API key)."""

    async def search(
        self,
        *,
        query: str,
        max_results: int,
        timeout_seconds: float,
    ) -> list[dict[str, str]]:
        # Strip any appended site: (...) clause so Google News RSS matches broadly;
        # domain trust filtering is applied deterministically in StockNewsWebSearchTool.
        clean_q = re.sub(r"\s*\([^)]*site:[^)]*\)\s*", " ", query).strip() or query
        rss_url = f"{_GOOGLE_NEWS_RSS_URL}?q={quote_plus(clean_q)}&hl=en-IN&gl=IN&ceid=IN:en"
        headers = {"User-Agent": _USER_AGENT}
        async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=True, headers=headers) as client:
            response = await client.get(rss_url)
            response.raise_for_status()
            return await asyncio.to_thread(parse_google_news_rss, response.text, max_results=max_results)


class WebSearchDiagnostics(BaseModel):
    """Diagnostic breakdown showing raw vs domain-filtered news results."""

    query: str
    scoped_query: str
    enabled: bool
    trusted_domains: list[str]
    raw_count: int = 0
    filtered_out_count: int = 0
    filtered_out_sample: list[dict[str, str]] = Field(default_factory=list)
    accepted_count: int = 0
    results: list[WebSearchResult] = Field(default_factory=list)
    error: str | None = None


class StockNewsWebSearchTool:
    """Searches trusted stock news domains and returns sanitized citations for AI agents."""

    def __init__(
        self,
        *,
        provider: WebSearchProvider | None = None,
        settings: Settings | None = None,
        trusted_domains: Sequence[str] | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._provider: WebSearchProvider = provider or GoogleNewsRSSSearchProvider()
        raw_domains = self._settings.TRUSTED_NEWS_DOMAINS if trusted_domains is None else trusted_domains
        self._trusted_domains: tuple[str, ...] = tuple(
            dict.fromkeys(normalize_domain(d) for d in raw_domains if normalize_domain(d))
        )

    @property
    def trusted_domains(self) -> tuple[str, ...]:
        """Configured trusted stock news hostnames."""
        return self._trusted_domains

    @property
    def enabled(self) -> bool:
        """Whether live web search is enabled via settings."""
        return self._settings.WEB_SEARCH_ENABLED

    async def search_with_diagnostics(
        self,
        query: str,
        *,
        max_results: int | None = None,
    ) -> WebSearchDiagnostics:
        """Run a trusted-domain search and return raw/filtered counts plus any error."""
        cleaned_query = sanitize_untrusted_text(query, max_len=200)
        use_site_clause = isinstance(self._provider, DuckDuckGoWebSearchProvider)
        scoped_query = (
            build_domain_scoped_query(cleaned_query, self._trusted_domains)
            if cleaned_query and use_site_clause
            else cleaned_query
        )
        base_diag = WebSearchDiagnostics(
            query=cleaned_query,
            scoped_query=scoped_query,
            enabled=self._settings.WEB_SEARCH_ENABLED,
            trusted_domains=list(self._trusted_domains),
        )

        if not self._settings.WEB_SEARCH_ENABLED:
            logger.info("Web search disabled (WEB_SEARCH_ENABLED=False)")
            base_diag.error = "WEB_SEARCH_ENABLED is false"
            return base_diag

        if not cleaned_query:
            base_diag.error = "Empty search query"
            return base_diag

        limit = max_results or self._settings.WEB_SEARCH_MAX_RESULTS
        # Request extra results so domain filtering still has enough trusted matches.
        fetch_limit = max(limit * 3, 10)

        try:
            raw_items = await self._provider.search(
                query=scoped_query,
                max_results=fetch_limit,
                timeout_seconds=self._settings.WEB_SEARCH_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            logger.warning("Trusted news web search failed for query=%r: %s", cleaned_query, exc)
            base_diag.error = f"{type(exc).__name__}: {exc}"
            return base_diag

        base_diag.raw_count = len(raw_items)
        results: list[WebSearchResult] = []
        filtered_out: list[dict[str, str]] = []
        seen_urls: set[str] = set()
        for item in raw_items:
            url = str(item.get("url", "")).strip()
            source_url = str(item.get("source_url", "")).strip()
            if not url or url in seen_urls:
                continue
            trust_candidate = source_url or url
            if self._trusted_domains and not is_trusted_domain(trust_candidate, self._trusted_domains):
                filtered_out.append(
                    {
                        "title": sanitize_untrusted_text(str(item.get("title", "")), max_len=160),
                        "url": url,
                        "domain": extract_domain(trust_candidate),
                    }
                )
                continue
            seen_urls.add(url)
            domain = extract_domain(trust_candidate) or extract_domain(url)
            title = sanitize_untrusted_text(str(item.get("title", "")), max_len=240)
            snippet = sanitize_untrusted_text(str(item.get("snippet", "")), max_len=320)
            if not title:
                continue
            results.append(
                WebSearchResult(
                    id=compute_result_id(url),
                    title=title,
                    url=url,
                    domain=domain,
                    source_name=str(item.get("source_name") or "").strip() or domain,
                    snippet=snippet,
                )
            )
            if len(results) >= limit:
                break

        base_diag.filtered_out_count = len(filtered_out)
        base_diag.filtered_out_sample = filtered_out[:5]
        base_diag.accepted_count = len(results)
        base_diag.results = results
        return base_diag

    async def search(
        self,
        query: str,
        *,
        max_results: int | None = None,
    ) -> list[WebSearchResult]:
        """Search configured trusted stock news domains and degrade safely on error."""
        diag = await self.search_with_diagnostics(query, max_results=max_results)
        return diag.results

    async def search_for_symbol_with_diagnostics(
        self,
        symbol: str,
        *,
        company_name: str | None = None,
        max_results: int | None = None,
    ) -> WebSearchDiagnostics:
        """Build a stock-focused search query and return full diagnostics."""
        base_ticker = symbol.upper().removesuffix(".NS").removesuffix(".BO").strip()
        if company_name and company_name.strip().upper() != base_ticker:
            query = f"{company_name.strip()} {base_ticker} NSE stock news"
        else:
            query = f"{base_ticker} NSE stock news"
        return await self.search_with_diagnostics(query, max_results=max_results)

    async def search_for_symbol(
        self,
        symbol: str,
        *,
        company_name: str | None = None,
        max_results: int | None = None,
    ) -> list[WebSearchResult]:
        """Build a stock-focused search query for an NSE symbol and fetch trusted news."""
        diag = await self.search_for_symbol_with_diagnostics(
            symbol,
            company_name=company_name,
            max_results=max_results,
        )
        return diag.results

    @staticmethod
    def to_news_entries(results: Sequence[WebSearchResult]) -> list[dict[str, str]]:
        """Convert search results into the dict shape expected by ``format_news_block``."""
        return [
            {
                "id": item.id,
                "source_name": item.source_name,
                "published_at": "web-search",
                "title": item.title,
                "summary": item.snippet,
                "url": item.url,
            }
            for item in results
        ]

    def as_langchain_metadata(self) -> dict[str, Any]:
        """Return safe tool metadata for observability and diagnostics."""
        return {
            "name": "search_trusted_stock_news",
            "enabled": self.enabled,
            "trusted_domains": list(self._trusted_domains),
            "max_results": self._settings.WEB_SEARCH_MAX_RESULTS,
        }
