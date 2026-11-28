"""Fetching layer: HTTP with sane defaults, plus RSS/Atom parsing.

Notes on this machine:
  * DNS resolves every public host into 198.18.0.0/15 (a transparent proxy),
    so hostname-based blocklists are useless here. `curl` works; some
    purpose-built fetchers refuse the range.
  * The network is slow: allow generous timeouts.
"""

from __future__ import annotations

import gzip
import html as html_mod
import io
import re
import socket
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import List, Optional
from urllib.parse import quote

DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36 Mote/0.1 (+reading agent)"
)
DEFAULT_TIMEOUT = 30


class FetchError(Exception):
    """Raised for a URL that cannot be fetched at all."""


def normalize_input_url(url: str) -> str:
    """Make a user-typed URL fetchable.

    People type "example.com" as often as "https://example.com". A URL
    with no scheme has no meaning to urllib, and a raw traceback is a
    poor way to learn that.
    """
    text = (url or "").strip()
    if not text:
        raise FetchError("empty URL")
    if text.startswith(("http://", "https://")):
        return text
    if "://" in text:
        # Some other scheme (file, ftp, ...). Let urllib decide.
        return text
    return "https://" + text


def sanitize_url(url: str) -> str:
    """Percent-encode the characters that make urllib raise.

    A space or a non-ASCII character in a typed URL makes
    ``http.client.InvalidURL`` escape the error handling: it descends
    from ``HTTPException``, not ``ValueError``.
    """
    text = normalize_input_url(url)
    match = re.match(r"^([a-zA-Z][a-zA-Z0-9+.-]*://)(.*)$", text)
    if not match:
        return text
    scheme, rest = match.group(1), match.group(2)
    parts = rest.split("/", 1)
    netloc = parts[0]
    path = parts[1] if len(parts) > 1 else ""
    netloc = quote(netloc, safe=":%@[]")
    if path:
        path = quote(path, safe="/:@!$&'()*+,;=~%?#")
    return scheme + netloc + ("/" + path if path else "")


@dataclass
class Response:
    url: str
    final_url: str = ""
    status: int = 0
    html: str = ""
    content_type: str = ""
    headers: dict = field(default_factory=dict)
    binary: bool = False

    @property
    def ok(self) -> bool:
        return isinstance(self.status, int) and 200 <= self.status < 300

    @property
    def is_pdf(self) -> bool:
        """True when the body is a PDF rather than text.

        A PDF served as text starts with "%PDF-" and is mostly
        unprintable. Printing it fills the terminal with binary.
        """
        if "pdf" in (self.content_type or "").lower():
            return True
        head = self.html[:1024]
        if head.startswith("%PDF-"):
            return True
        # Binary content decoded as text: mostly unprintable characters.
        if head:
            printable = sum(
                1 for ch in head if ch.isprintable() or ch in "\r\n\t"
            )
            if printable / len(head) < 0.85:
                return True
        return False


def _decompress(raw: bytes, encoding: str) -> bytes:
    encoding = (encoding or "").lower()
    if "gzip" in encoding:
        try:
            return gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
        except OSError:
            return raw
    return raw


def _meta_refresh_target(html_text: str) -> str:
    """Find a ``<meta http-equiv="refresh">`` target, if any.

    Some sites redirect with a meta tag rather than an HTTP status. The
    article URL then returns a stub of a few hundred bytes saying
    "click here to be redirected".
    """
    match = re.search(
        r'<meta[^>]+http-equiv=["\']?refresh["\']?[^>]*content=["\']'
        r"\s*\d+\s*;\s*url\s*=\s*([^;\"']+)",
        html_text,
        re.I,
    )
    if match:
        return html_mod.unescape(match.group(1).strip())
    match = re.search(
        r'<meta[^>]+content=["\']\s*\d+\s*;\s*url\s*=\s*([^;\"\']+)'
        r'["\'][^>]*http-equiv=["\']?refresh',
        html_text,
        re.I,
    )
    if match:
        return html_mod.unescape(match.group(1).strip())
    return ""


def fetch(
    url: str,
    timeout: int = DEFAULT_TIMEOUT,
    user_agent: str = DEFAULT_UA,
    max_bytes: int = 8 * 1024 * 1024,
    accept: str = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    follow_meta_refresh: bool = True,
) -> Response:
    """GET a URL and return the decoded body.

    One meta-refresh hop is followed: some sites redirect with a tag
    instead of an HTTP status, and the response is otherwise a stub.
    """
    url = normalize_input_url(url)
    resp = _fetch_once(url, timeout, user_agent, max_bytes, accept)

    if follow_meta_refresh and resp.ok and len(resp.html) < 4096:
        target = _meta_refresh_target(resp.html)
        if target:
            target = normalize_input_url(target)
            if target != resp.final_url:
                second = _fetch_once(target, timeout, user_agent, max_bytes, accept)
                if second.ok:
                    second.final_url = target
                    return second
    return resp


def _fetch_once(
    url: str,
    timeout: int,
    user_agent: str,
    max_bytes: int,
    accept: str,
) -> Response:
    """Perform one HTTP request."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": accept,
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate",
            "Connection": "close",
        },
    )
    resp = Response(url=url)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as raw:
            resp.status = raw.status
            resp.final_url = raw.geturl()
            resp.content_type = raw.headers.get("Content-Type", "")
            resp.headers = dict(raw.headers)
            data = raw.read(max_bytes)
            data = _decompress(data, raw.headers.get("Content-Encoding", ""))
            charset = "utf-8"
            match = re.search(r"charset=([\w\-]+)", resp.content_type, re.I)
            if match:
                charset = match.group(1)
            try:
                resp.html = data.decode(charset, errors="replace")
            except LookupError:
                resp.html = data.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        resp.status = exc.code
        resp.final_url = exc.geturl()
        resp.content_type = exc.headers.get("Content-Type", "") if exc.headers else ""
        try:
            body = exc.read(max_bytes)
            resp.html = body.decode("utf-8", errors="replace")
        except Exception:
            resp.html = ""
    except (urllib.error.URLError, socket.timeout, OSError, ValueError) as exc:
        resp.status = 0
        resp.html = ""
        resp.headers["error"] = str(exc)
    except Exception as exc:  # http.client.InvalidURL and friends
        resp.status = 0
        resp.html = ""
        resp.headers["error"] = f"{type(exc).__name__}: {exc}"
    return resp


# ---------------------------------------------------------------------------
# Feeds
# ---------------------------------------------------------------------------


@dataclass
class FeedItem:
    title: str = ""
    link: str = ""
    summary: str = ""
    published: str = ""
    author: str = ""


@dataclass
class Feed:
    title: str = ""
    link: str = ""
    description: str = ""
    items: List[FeedItem] = field(default_factory=list)


def _strip_ns(tag: str) -> str:
    return tag.split("}")[-1].lower()


def _parse_xml_lenient(xml_text: str):
    """Parse XML, recovering from common real-world malformation.

    Feeds in the wild are frequently not well-formed XML: an unescaped
    ``&`` in a title, a stray control character, a missing closing tag.
    ``xml.etree`` rejects the whole document for any of these, so one bad
    ampersand silently costs every item in the feed.

    The recovery order:

    1. Parse as-is.
    2. Escape bare ampersands (not already part of an entity).
    3. Drop characters XML forbids outright.
    4. Escape stray ``<`` that appear where an entity was meant.
    """
    try:
        return ET.fromstring(xml_text.strip()), False
    except ET.ParseError:
        pass

    repaired = re.sub(
        r"&(?!#\d+;|#x[0-9A-Fa-f]+;|[A-Za-z][A-Za-z0-9]{1,31};)",
        "&amp;",
        xml_text,
    )
    try:
        return ET.fromstring(repaired.strip()), True
    except ET.ParseError:
        pass

    # Strip characters that are illegal in XML 1.0.
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", repaired)
    try:
        return ET.fromstring(cleaned.strip()), True
    except ET.ParseError:
        pass

    # Last resort: escape '<' that is not part of a tag.
    cleaned = re.sub(r"<(?![a-zA-Z!?/])", "&lt;", cleaned)
    try:
        return ET.fromstring(cleaned.strip()), True
    except ET.ParseError:
        return None, False


def _text_of(elem) -> str:
    return "".join(elem.itertext()).strip() if elem is not None else ""


def _plain(summary: str) -> str:
    """Turn an HTML fragment in a feed description into plain text.

    Feeds routinely put markup in ``<description>``: Atom's ``<content>`` is
    often type="html", and many RSS feeds wrap a link in a paragraph.
    """
    if not summary:
        return ""
    if "<" not in summary:
        return " ".join(summary.split())
    from . import htmltext

    doc = htmltext.extract(f"<html><body><div>{summary}</div></body></html>")
    text = doc.text().strip()
    if text:
        return " ".join(text.split())
    # Fall back to stripping tags by hand if extraction found nothing.
    stripped = re.sub(r"<[^>]+>", " ", summary)
    return " ".join(html_mod.unescape(stripped).split())


def _find_local(parent, name: str):
    """Find a child by local name, ignoring XML namespaces."""
    if parent is None:
        return None
    for child in parent:
        if _strip_ns(child.tag) == name.lower():
            return child
    return None


def _find_all_local(parent, name: str) -> List:
    if parent is None:
        return []
    return [c for c in parent if _strip_ns(c.tag) == name.lower()]


def parse_feed(xml_text: str) -> Feed:
    """Parse an RSS 2.0 or Atom feed.

    Malformed XML is repaired where possible rather than discarded: a feed
    with one unescaped ampersand should still yield its items.
    """
    feed = Feed()
    root, repaired = _parse_xml_lenient(xml_text)
    if root is None:
        return feed

    root_name = _strip_ns(root.tag)

    if root_name == "rss":
        channel = _find_local(root, "channel")
        if channel is None:
            return feed
    elif root_name == "feed":
        channel = root
    else:
        channel = _find_local(root, "channel") or root

    feed.title = _text_of(_find_local(channel, "title"))
    feed.link = _text_of(_find_local(channel, "link"))
    feed.description = _text_of(_find_local(channel, "description"))

    items = _find_all_local(channel, "item")
    if items:
        for item in items:
            link = ""
            link_el = _find_local(item, "link")
            if link_el is not None:
                link = (link_el.text or "").strip()
            creator = _find_local(item, "creator")
            feed.items.append(
                FeedItem(
                    title=_text_of(_find_local(item, "title")),
                    link=link,
                    summary=_plain(_text_of(_find_local(item, "description"))),
                    published=_text_of(_find_local(item, "pubDate")),
                    author=_text_of(_find_local(item, "author")) or _text_of(creator),
                )
            )
        return feed

    # Atom
    entries = _find_all_local(channel, "entry")
    for entry in entries:
        link = ""
        for link_el in _find_all_local(entry, "link"):
            rel = link_el.get("rel", "alternate")
            if rel == "alternate" and link_el.get("href"):
                link = link_el.get("href")
                break
        if not link:
            link_el = _find_local(entry, "link")
            link = _text_of(link_el)
        author_el = _find_local(entry, "author")
        author = ""
        if author_el is not None:
            author = _text_of(_find_local(author_el, "name"))
        summary = _plain(
            _text_of(_find_local(entry, "summary")) or _text_of(_find_local(entry, "content"))
        )
        feed.items.append(
            FeedItem(
                title=_text_of(_find_local(entry, "title")),
                link=link,
                summary=summary,
                published=_text_of(_find_local(entry, "updated"))
                or _text_of(_find_local(entry, "published")),
                author=author,
            )
        )
    return feed


__all__ = [
    "Feed",
    "FeedItem",
    "FetchError",
    "Response",
    "fetch",
    "normalize_input_url",
    "parse_feed",
    "sanitize_url",
]
