"""Recover article text from pages whose body is not in the main HTML flow.

Modern sites often render article bodies with JavaScript, leaving the
server response with little or no prose. Three places still hold the text:

1. JSON-LD (``<script type="application/ld+json">``) — ``articleBody``,
   ``description``, ``headline``. This is the standard, so try it first.
2. Embedded JSON payloads (Substack, Next.js, Nuxt) with a ``body_html``
   or ``articleContent`` field.
3. ``<meta property="og:description">`` as a last-ditch summary.

Each helper returns plain text or Markdown; the caller decides which to use.
"""

from __future__ import annotations

import html as html_mod
import json
import re
from typing import List, Optional, Tuple

from . import htmltext
from . import siteapi

# Keys that commonly hold the rendered article body.
_BODY_KEYS = (
    "body_html", "bodyHtml", "articleContent", "article_content",
    "post_body", "postBody", "content_html", "contentHtml",
    "html", "body",
)

# JSON-LD types that describe an article.
_ARTICLE_TYPES = {
    "article", "newsarticle", "blogposting", "techarticle", "scholarlyarticle",
    "report", "webpage", "socialmediaposting",
}


def _iter_jsonld_objects(payload) -> List[dict]:
    """Flatten a JSON-LD document into a list of objects."""
    found: List[dict] = []

    def walk(node):
        if isinstance(node, dict):
            found.append(node)
            graph = node.get("@graph")
            if isinstance(graph, list):
                for item in graph:
                    walk(item)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(payload)
    return found


def _jsonld_text(value) -> str:
    """Pull readable prose out of a JSON-LD field."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n\n".join(part for part in (_jsonld_text(v) for v in value) if part)
    if isinstance(value, dict):
        for key in ("text", "articleBody", "value", "content", "name"):
            if key in value:
                return _jsonld_text(value[key])
    return ""


def extract_jsonld(html_text: str) -> dict:
    """Return metadata and body text from JSON-LD blocks.

    The result has keys: ``headline``, ``date``, ``author``, ``text``.
    ``text`` is empty when JSON-LD carries no article body.
    """
    result = {"headline": "", "date": "", "author": "", "text": ""}
    for match in re.finditer(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html_text,
        re.S | re.I,
    ):
        raw = match.group(1).strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            continue
        for obj in _iter_jsonld_objects(payload):
            types = obj.get("@type", "")
            type_list = types if isinstance(types, list) else [types]
            type_names = {str(t).lower() for t in type_list}
            if not (type_names & _ARTICLE_TYPES):
                # Still allow a body-bearing object without a type.
                if not any(k in obj for k in ("articleBody", "headline")):
                    continue
            body = _jsonld_text(obj.get("articleBody", ""))
            if body and len(body) > len(result["text"]):
                result["text"] = body
            headline = _jsonld_text(obj.get("headline", ""))
            if headline and not result["headline"]:
                result["headline"] = headline
            date = _jsonld_text(obj.get("datePublished", "")) or _jsonld_text(
                obj.get("dateCreated", "")
            )
            if date and not result["date"]:
                result["date"] = date
            author = obj.get("author", "")
            author_name = _jsonld_text(author)
            if author_name and not result["author"]:
                result["author"] = author_name
    return result


def extract_embedded_json(html_text: str) -> str:
    """Find an article body hidden in an embedded JSON payload."""
    # The body field holds HTML, so its JSON string contains escaped quotes
    # and angle brackets. A non-greedy match to the next plain quote breaks
    # on those; instead scan for the closing quote that is not preceded by
    # a backslash.
    for key in _BODY_KEYS:
        for match in re.finditer(r'"' + re.escape(key) + r'"\s*:\s*"', html_text):
            start = match.end()
            index = start
            length = len(html_text)
            while index < length:
                char = html_text[index]
                if char == "\\":
                    index += 2
                    continue
                if char == '"':
                    break
                index += 1
            raw_value = html_text[start:index]
            try:
                decoded = json.loads(f'"{raw_value}"')
            except (ValueError, TypeError):
                decoded = raw_value.replace('\\"', '"').replace("\\/", "/")
            decoded = html_mod.unescape(decoded)
            if "<" in decoded and len(decoded) > 20:
                return decoded
    return ""


def _meta_content(html_text: str, name: str) -> str:
    pattern = (
        r'<meta[^>]+(?:property|name)=["\']' + re.escape(name) + r'["\']'
        r'[^>]*content=["\'](.*?)["\']'
    )
    match = re.search(pattern, html_text, re.S | re.I)
    if match:
        return html_mod.unescape(match.group(1)).strip()
    return ""


def _looks_like_site_description(html_text: str, candidate: str) -> bool:
    """True when a recovered summary is really the site's boilerplate.

    Some sites put their own "about" copy in og:description when the
    article body is rendered client-side. Recovering that gives a
    plausible-looking paragraph that is not the article, which is worse
    than reporting nothing.
    """
    if not candidate:
        return False

    lowered = candidate.lower()
    markers = (
        "知乎，中文互联网", "欢迎来到", "sign up", "subscribe to our",
        "is a magazine of", "newsletter", "our mission", "about us",
        "版权所有", "版权所有。", "powered by rss",
    )
    for marker in markers:
        if marker in lowered:
            return True

    # If the candidate largely repeats the page title, it is the site name.
    title = _meta_content(html_text, "og:title") or _meta_content(html_text, "title")
    site_name = _meta_content(html_text, "og:site_name")
    for candidate_text in (title, site_name):
        if candidate_text and len(candidate_text) > 8:
            if candidate_text.lower() in lowered:
                return True
    return False


def recover(html_text: str, url: str = "", fetch_fn=None) -> Tuple[str, str]:
    """Best-effort recovery of article text from a JS-rendered page.

    Returns ``(title, body_markdown)``. Both are empty when nothing could
    be recovered. The title is often better in the recovered source than
    in the page: a client-rendered page's ``<title>`` is often just the
    site's name.
    """
    # 0. A JSON endpoint the page's own scripts point at. This is what
    # serves the body when the page is fully client-rendered.
    if fetch_fn is not None and url:
        api_title, api_text = siteapi.try_api_endpoint(html_text, url, fetch_fn)
        if api_text:
            return api_title, api_text

    # 1. JSON-LD article body.
    jsonld = extract_jsonld(html_text)
    if jsonld["text"].strip():
        doc = htmltext.extract(
            f"<html><body><div>{jsonld['text']}</div></body></html>"
        )
        text = doc.markdown().strip()
        if text:
            return jsonld["headline"], text

    # 2. Embedded JSON payload holding rendered HTML.
    embedded = extract_embedded_json(html_text)
    if embedded:
        doc = htmltext.extract(f"<html><body>{embedded}</body></html>")
        text = doc.markdown().strip()
        if text:
            return "", text

    # 3. Meta description, unless it is really the site's boilerplate.
    for prop in ("og:description", "description", "twitter:description"):
        value = _meta_content(html_text, prop)
        if len(value) > 80 and not _looks_like_site_description(html_text, value):
            return "", value
    return "", ""


__all__ = [
    "extract_embedded_json",
    "extract_jsonld",
    "recover",
]
