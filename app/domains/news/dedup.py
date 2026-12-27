"""Pure URL canonicalization, sanitization, and deduplication helpers."""

from __future__ import annotations

import hashlib
import html
import re
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from rapidfuzz import fuzz

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")
_TRACKING_PARAM_PREFIXES = ("utm_", "ga_", "fbclid", "gclid", "mc_", "ref", "oc")


def sanitize_text(value: str | None, *, max_length: int | None = None) -> str:
    """Strip HTML tags, control characters, and collapse whitespace.

    Treats external RSS content as untrusted data to mitigate prompt injection
    and malformed markup.
    """
    if not value:
        return ""
    unescaped = html.unescape(value)
    no_tags = _HTML_TAG_RE.sub(" ", unescaped)
    no_ctrl = _CONTROL_CHAR_RE.sub("", no_tags)
    collapsed = _WHITESPACE_RE.sub(" ", no_ctrl).strip()
    if max_length is not None and len(collapsed) > max_length:
        return collapsed[:max_length].rstrip()
    return collapsed


def canonicalize_url(raw_url: str) -> str:
    """Normalize an article URL by dropping fragments and tracking query params."""
    stripped = raw_url.strip()
    if not stripped:
        return ""
    parts = urlsplit(stripped)
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/") or "/"
    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not k.lower().startswith(_TRACKING_PARAM_PREFIXES)
    ]
    filtered_query.sort()
    query = urlencode(filtered_query)
    return urlunsplit((scheme, netloc, path, query, ""))


def compute_content_hash(title: str, canonical_url: str) -> str:
    """Return a deterministic SHA-256 hex digest for a normalized title + URL."""
    payload = f"{title.strip().lower()}|{canonical_url.strip().lower()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def find_fuzzy_duplicate(
    title: str,
    candidates: Sequence[tuple[UUID, str]],
    *,
    threshold: float = 85.0,
) -> UUID | None:
    """Find the first candidate whose title matches ``title`` above ``threshold``.

    Uses ``rapidfuzz.fuzz.token_set_ratio`` so reordered words or outlet suffixes
    are reliably detected as near-duplicates.
    """
    normalized = title.strip().lower()
    if not normalized or not candidates:
        return None
    best_id: UUID | None = None
    best_score = 0.0
    for candidate_id, candidate_title in candidates:
        score = float(fuzz.token_set_ratio(normalized, candidate_title.strip().lower()))
        if score >= threshold and score > best_score:
            best_score = score
            best_id = candidate_id
    return best_id
