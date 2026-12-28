"""Prompt-injection sanitization helpers for untrusted external text."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HTML_RE = re.compile(r"<[^>]+>")


def sanitize_untrusted_text(raw: str, max_len: int = 400) -> str:
    """Strip HTML tags and control characters from external text (e.g. RSS)."""
    cleaned = _HTML_RE.sub("", raw)
    cleaned = _CTRL_RE.sub("", cleaned).strip()
    return cleaned[:max_len]


def format_news_block(news_items: Sequence[dict[str, str]]) -> str:
    """Format trusted web search news items inside deterministic untrusted boundaries."""
    if not news_items:
        return "No trusted web news items found for this symbol."
    lines: list[str] = []
    for item in news_items:
        nid = sanitize_untrusted_text(item.get("id", ""), max_len=64)
        source = sanitize_untrusted_text(item.get("source_name", "unknown"), max_len=80)
        pub = sanitize_untrusted_text(item.get("published_at", "unknown"), max_len=40)
        title = sanitize_untrusted_text(item.get("title", ""), max_len=240)
        summary = sanitize_untrusted_text(item.get("summary", ""), max_len=320)
        url = sanitize_untrusted_text(item.get("url", ""), max_len=240)
        if url:
            lines.append(
                f"- id={nid} | source={source} | published={pub} | title={title} | summary={summary} | url={url}"
            )
        else:
            lines.append(f"- id={nid} | source={source} | published={pub} | title={title} | summary={summary}")
    return "\n".join(lines)
