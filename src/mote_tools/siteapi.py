"""Site-specific fallbacks for pages that render their content client-side.

Some sites serve an article page that contains no prose at all: the body
is fetched by JavaScript after load. The prose still exists somewhere —
usually a JSON endpoint the page itself calls.

The mechanism here is generic rather than a list of hardcoded URLs:

1. Look for an API URL the page's own JavaScript mentions near the
   article markup (``/api/4/news/<id>`` style paths).
2. Fetch that endpoint and look for an HTML-bearing field in the JSON
   (``body``, ``content``, ``html``).
3. Render that HTML.

If no API URL can be discovered, nothing happens — the caller falls back
to the other recovery strategies.
"""

from __future__ import annotations

import json
import re
from typing import List, Optional, Tuple

from . import htmltext

# Paths that commonly carry a JSON representation of the page's content.
_API_PATH_HINTS = (
    r"/api/\d+/[a-z]+/\d+",
    r"/api/v\d+/[a-z]+/\d+",
    r"/api/[a-z]+/\d+",
    r"/rest/[a-z]+/\d+",
)

# Resource names used by the APIs behind common article hosts.
_API_RESOURCES = ("news", "articles", "article", "stories", "story", "posts")

# JSON fields that may hold rendered HTML.
_HTML_FIELDS = ("body", "content", "html", "text", "articleBody")

# A URL is only worth trying if the page looks like it needs one.
_MIN_PAGE_BYTES = 2000


def _find_api_urls(html_text: str, page_url: str) -> List[str]:
    """Find JSON endpoints that might carry the page's content.

    Two sources: paths the page's own scripts spell out, and paths
    derived from the article id in the page URL. The second is needed
    because many sites build their API path in JavaScript and never
    write it into the HTML.
    """
    found: List[str] = []
    for pattern in _API_PATH_HINTS:
        for match in re.finditer(pattern, html_text):
            path = match.group(0)
            if path not in found:
                found.append(path)

    # Derive candidates from the id at the end of the page URL.
    match = re.match(r"(https?://[^/]+)(/.*)?", page_url or "")
    if match:
        base, path = match.group(1), match.group(2) or ""
        tail = path.rstrip("/").rsplit("/", 1)[-1]
        if tail.isdigit():
            for resource in _API_RESOURCES:
                for version in ("4", "v4"):
                    candidate = f"/api/{version}/{resource}/{tail}"
                    if candidate not in found:
                        found.append(candidate)
    return found[:10]


def _absolute(path: str, page_url: str) -> str:
    if path.startswith("http://") or path.startswith("https://"):
        return path
    if not page_url:
        return ""
    match = re.match(r"(https?://[^/]+)(/.*)?", page_url)
    if not match:
        return ""
    base = match.group(1)
    if path.startswith("/"):
        return base + path
    return base + "/" + path


def _html_from_json(payload) -> str:
    """Find an HTML-bearing field in a decoded JSON payload."""
    if isinstance(payload, dict):
        for field in _HTML_FIELDS:
            value = payload.get(field)
            if isinstance(value, str) and "<" in value and len(value) > 30:
                return value
        for value in payload.values():
            found = _html_from_json(value)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _html_from_json(item)
            if found:
                return found
    return ""


def _title_from_json(payload) -> str:
    if isinstance(payload, dict):
        title = payload.get("title")
        if isinstance(title, str) and title.strip():
            return title.strip()
        for value in payload.values():
            found = _title_from_json(value)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _title_from_json(item)
            if found:
                return found
    return ""


def try_api_endpoint(
    page_html: str,
    page_url: str,
    fetch_fn,
    timeout: int = 20,
) -> Tuple[str, str]:
    """Look for a JSON endpoint carrying the article body.

    Returns ``(title, body_markdown)``; both empty when nothing worked.
    """
    if len(page_html) < _MIN_PAGE_BYTES or not page_url:
        return "", ""

    for path in _find_api_urls(page_html, page_url):
        url = _absolute(path, page_url)
        if not url:
            continue
        try:
            response = fetch_fn(url, timeout=timeout)
        except Exception:
            continue
        if not getattr(response, "ok", False):
            continue
        raw = getattr(response, "html", "") or ""
        if not raw.strip():
            continue
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            continue
        body_html = _html_from_json(payload)
        if not body_html:
            continue
        doc = htmltext.extract(f"<html><body>{body_html}</body></html>")
        text = doc.markdown().strip()
        if len(text) < 120:
            continue
        return _title_from_json(payload), text
    return "", ""


__all__ = ["try_api_endpoint"]
