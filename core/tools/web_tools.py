"""
Live web search via DuckDuckGo (no API key, no cost).

The ``ddgs`` package was renamed from ``duckduckgo_search``; both are tried so a
stale virtualenv keeps working.  Results are flattened to plain text and HTML
entities are decoded, because the previous version left raw entity codes in the
snippet (``&#x27;``) that then got read aloud by the speech engine.
"""

from __future__ import annotations

import html
import logging
from typing import Any, Dict, List

logger = logging.getLogger("JARVIS.WebTools")


def _load_backend():
    """Return a DDGS class from whichever package is installed."""
    try:
        from ddgs import DDGS  # type: ignore

        return DDGS
    except ImportError:
        pass
    try:
        from duckduckgo_search import DDGS  # type: ignore

        return DDGS
    except ImportError:
        return None


def _clean(text: str) -> str:
    """Decode entities and collapse whitespace."""
    if not text:
        return ""
    return " ".join(html.unescape(text).split())


def search_web(query: str, max_results: int = 3, **kwargs) -> str:
    """Search the web and return short, readable results with links."""
    clean_query = (query or "").strip()
    if not clean_query:
        return "Search query cannot be empty."

    DDGS = _load_backend()
    if DDGS is None:
        return (
            "Web search is unavailable because the 'ddgs' package is not installed. "
            "Run: pip install ddgs"
        )

    results: List[Dict[str, Any]] = []
    try:
        with DDGS() as client:
            results = list(client.text(clean_query, max_results=max(1, min(int(max_results), 10))))
    except Exception as exc:  # network, rate limit, parser change...
        logger.error("Web search failed for %r: %s", clean_query, exc)
        return f"Could not complete the web search: {exc}"

    if not results:
        return f"No web results found for '{clean_query}'."

    formatted: List[str] = []
    for index, item in enumerate(results, 1):
        title = _clean(item.get("title", "")) or "(untitled)"
        snippet = _clean(item.get("body", ""))
        link = item.get("href") or item.get("url") or ""
        formatted.append(f"[{index}] {title}\nSnippet: {snippet}\nLink: {link}")

    return "\n\n".join(formatted)


def search_news(query: str, max_results: int = 4, **kwargs) -> str:
    """Search recent news headlines for a topic."""
    DDGS = _load_backend()
    if DDGS is None:
        return "News search is unavailable because the 'ddgs' package is not installed."

    try:
        with DDGS() as client:
            results = list(client.news(query, max_results=max(1, min(int(max_results), 10))))
    except Exception as exc:
        logger.error("News search failed for %r: %s", query, exc)
        return f"Could not complete the news search: {exc}"

    if not results:
        return f"No recent news found for '{query}'."

    lines = []
    for index, item in enumerate(results, 1):
        title = _clean(item.get("title", ""))
        source = _clean(item.get("source", ""))
        date = _clean(item.get("date", ""))
        link = item.get("url") or item.get("href") or ""
        meta = " – ".join(part for part in (source, date) if part)
        lines.append(f"[{index}] {title}\n{meta}\nLink: {link}")

    return "\n\n".join(lines)
