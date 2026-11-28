"""Persistent store for feed items, so nothing is read twice.

Design decision — what counts as "the same item"?

Primary identity is the **URL**, normalized aggressively:

  * lowercase the host, drop a leading ``www.``
  * drop the fragment
  * drop tracking parameters (``utm_*``, ``fbclid``, ``gclid``, ``ref``,
    ``mc_cid``, …) that make two links to one article look different
  * sort the remaining query parameters
  * strip a trailing slash

Titles are a **secondary** identity. The same article syndicated under two
different URLs (a blog post and a discussion of it) is caught by comparing
normalized titles. Titles alone are never a primary key: they get edited,
and two different articles can share one.

Published dates are stored for ordering, never for identity.

The store is a plain SQLite file so it stays inspectable with the `sqlite3`
CLI and survives across runs.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Query parameters that identify the campaign, not the article.
TRACKING_PARAMS = {
    "fbclid", "gclid", "gbraid", "wbraid", "msclkid", "yclid", "igshid",
    "mc_cid", "mc_eid", "ref", "ref_src", "ref_url", "referrer", "source",
    "spm", "scm", "share_id", "sharer", "si", "feature",
}

# Prefixes for tracking parameters that vary by campaign.
TRACKING_PREFIXES = ("utm_", "pk_", "ga_", "hsa_", "at_", "ns_", "cmp_")

# Suffixes publishers append to a title, e.g. "Foo - The Site".
TITLE_SEPARATORS = (" | ", " - ", " — ", " :: ", " » ", " -- ")

# Feed boilerplate that carries no information for a reader.
# hnrss.org puts a link block in every <description>.
_NOISE_SUMMARY = re.compile(
    r"^\s*(article\s*url|comments\s*url)\s*:\s*https?://\S+\s*"
    r"(\(\s*comments\s*url\s*:\s*https?://\S+\s*\))?\s*",
    re.IGNORECASE,
)


def clean_summary(summary: str) -> str:
    """Drop feed boilerplate that says nothing to a reader."""
    if not summary:
        return ""
    text = summary.strip()
    previous = None
    # Feed boilerplate can repeat; strip repeatedly until it stops changing.
    while previous != text:
        previous = text
        text = _NOISE_SUMMARY.sub("", text).strip()
    return text

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id       INTEGER PRIMARY KEY,
    url      TEXT UNIQUE NOT NULL,
    title    TEXT,
    added_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    id         INTEGER PRIMARY KEY,
    url_key    TEXT UNIQUE NOT NULL,
    title_key  TEXT,
    title      TEXT,
    link       TEXT,
    summary    TEXT,
    published  REAL,
    published_raw TEXT,
    source_id  INTEGER REFERENCES sources(id),
    source_url TEXT,
    first_seen REAL NOT NULL,
    seen_at    REAL
);

CREATE INDEX IF NOT EXISTS idx_items_title_key ON items(title_key);
CREATE INDEX IF NOT EXISTS idx_items_seen ON items(seen_at);
CREATE INDEX IF NOT EXISTS idx_items_published ON items(published);
"""


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------


def normalize_url(url: str) -> str:
    """Reduce a URL to a comparable form."""
    if not url:
        return ""
    url = url.strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return url.lower()

    scheme = (parts.scheme or "https").lower()
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if parts.port and parts.port not in (80, 443):
        host = f"{host}:{parts.port}"

    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    if not path:
        path = "/"

    kept = []
    for key, value in parse_qsl(parts.query, keep_blank_values=False):
        lowered = key.lower()
        if lowered in TRACKING_PARAMS:
            continue
        if lowered.startswith(TRACKING_PREFIXES):
            continue
        kept.append((key, value))
    kept.sort()
    query = urlencode(kept)

    return urlunsplit((scheme, host, path, query, ""))


def normalize_title(title: str) -> str:
    """Reduce a title to a comparable form, dropping publisher suffixes."""
    if not title:
        return ""
    text = title.strip()
    for separator in TITLE_SEPARATORS:
        # Only consider a trailing suffix, never a separator inside the title.
        index = text.rfind(separator)
        if index <= 0:
            continue
        suffix = text[index + len(separator):].strip()
        if not suffix or len(suffix) > 40:
            continue
        # A publisher suffix is a short name: one to four words, no sentence
        # punctuation. "and then a very long continuation here" is part of the
        # title, not a publisher.
        if len(suffix.split()) > 4:
            continue
        if re.search(r"[.!?;,]", suffix):
            continue
        text = text[:index]
        break
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def url_key(url: str) -> str:
    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()[:32]


def title_key(title: str) -> str:
    normalized = normalize_title(title)
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------

_DATE_FORMATS = (
    "%a, %d %b %Y %H:%M:%S %z",
    "%a, %d %b %Y %H:%M:%S %Z",
    "%a, %d %b %Y %H:%M:%S",
    "%d %b %Y %H:%M:%S %z",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d",
)


def parse_date(value: str) -> Optional[float]:
    """Parse an RFC-822 or ISO-8601 timestamp into a unix time."""
    if not value:
        return None
    text = value.strip()
    # ISO with a trailing Z and fractional seconds.
    iso = text.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(iso).timestamp()
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except ValueError:
            continue
    return None


def format_date(timestamp: Optional[float]) -> str:
    if not timestamp:
        return ""
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


@dataclass
class Item:
    id: int
    title: str
    link: str
    summary: str
    published: Optional[float]
    published_raw: str
    source_url: str
    first_seen: float
    seen_at: Optional[float]


@dataclass
class AddResult:
    added: List[Item] = None
    duplicates: int = 0

    def __post_init__(self):
        if self.added is None:
            self.added = []


class Store:
    """SQLite-backed record of known feed items."""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = Path(path or default_db_path())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- sources ------------------------------------------------------------

    def add_source(self, url: str, title: str = "") -> int:
        existing = self.db.execute(
            "SELECT id FROM sources WHERE url = ?", (url,)
        ).fetchone()
        if existing:
            if title:
                self.db.execute(
                    "UPDATE sources SET title = ? WHERE id = ?", (title, existing["id"])
                )
                self.db.commit()
            return existing["id"]
        cursor = self.db.execute(
            "INSERT INTO sources (url, title, added_at) VALUES (?, ?, ?)",
            (url, title, time.time()),
        )
        self.db.commit()
        return int(cursor.lastrowid)

    def remove_source(self, url: str) -> bool:
        row = self.db.execute("SELECT id FROM sources WHERE url = ?", (url,)).fetchone()
        if not row:
            return False
        self.db.execute("DELETE FROM items WHERE source_id = ?", (row["id"],))
        self.db.execute("DELETE FROM sources WHERE id = ?", (row["id"],))
        self.db.commit()
        return True

    def list_sources(self) -> List[sqlite3.Row]:
        return list(self.db.execute("SELECT * FROM sources ORDER BY id"))

    # -- items --------------------------------------------------------------

    def add_item(
        self,
        title: str,
        link: str,
        summary: str = "",
        published_raw: str = "",
        source_id: Optional[int] = None,
        source_url: str = "",
    ) -> Tuple[bool, Optional[Item]]:
        """Record an item.

        Returns ``(is_new, item)``. An item whose normalized URL was seen
        before, or whose normalized title matches a previously seen item,
        is not added again.

        A known item is still *refreshed*: if the feed now carries better
        metadata for it (a summary that was empty or boilerplate before, a
        published date that appeared later), the stored row is updated.
        Stored data should not be frozen just because it was seen first.
        """
        u_key = url_key(link)
        t_key = title_key(title)

        existing = self.db.execute(
            "SELECT * FROM items WHERE url_key = ?", (u_key,)
        ).fetchone()
        if existing:
            self._refresh(existing, title, link, summary, published_raw,
                          source_id, source_url)
            return False, self._to_item(existing)

        if t_key:
            existing = self.db.execute(
                "SELECT * FROM items WHERE title_key = ? ORDER BY id LIMIT 1",
                (t_key,),
            ).fetchone()
            if existing:
                self._refresh(existing, title, link, summary, published_raw,
                              source_id, source_url)
                return False, self._to_item(existing)

        published = parse_date(published_raw)
        cursor = self.db.execute(
            """INSERT INTO items
               (url_key, title_key, title, link, summary, published, published_raw,
                source_id, source_url, first_seen, seen_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
            (
                u_key,
                t_key,
                title,
                link,
                summary,
                published,
                published_raw,
                source_id,
                source_url,
                time.time(),
            ),
        )
        self.db.commit()
        row = self.db.execute(
            "SELECT * FROM items WHERE id = ?", (cursor.lastrowid,)
        ).fetchone()
        return True, self._to_item(row)

    def _refresh(
        self,
        row: sqlite3.Row,
        title: str,
        link: str,
        summary: str,
        published_raw: str,
        source_id: Optional[int],
        source_url: str,
    ) -> None:
        """Update a known item when the feed carries better metadata."""
        updates: List = []
        values: List = []

        if title and title != (row["title"] or ""):
            updates.append("title = ?")
            values.append(title)
        if summary and summary != (row["summary"] or ""):
            updates.append("summary = ?")
            values.append(summary)
        if published_raw and not row["published_raw"]:
            published = parse_date(published_raw)
            if published:
                updates.append("published = ?")
                values.append(published)
                updates.append("published_raw = ?")
                values.append(published_raw)
        if source_id and not row["source_id"]:
            updates.append("source_id = ?")
            values.append(source_id)
        if source_url and not row["source_url"]:
            updates.append("source_url = ?")
            values.append(source_url)

        if not updates:
            return
        values.append(row["id"])
        self.db.execute(
            f"UPDATE items SET {', '.join(updates)} WHERE id = ?", values
        )
        self.db.commit()

    def unseen(self, limit: int = 50, source_url: Optional[str] = None) -> List[Item]:
        query = "SELECT * FROM items WHERE seen_at IS NULL"
        params: List = []
        if source_url:
            query += " AND source_url = ?"
            params.append(source_url)
        query += " ORDER BY COALESCE(published, first_seen) DESC LIMIT ?"
        params.append(limit)
        return [self._to_item(r) for r in self.db.execute(query, params)]

    def mark_seen(self, item_ids: Iterable[int]) -> int:
        ids = list(item_ids)
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        cursor = self.db.execute(
            f"UPDATE items SET seen_at = ? WHERE id IN ({placeholders}) AND seen_at IS NULL",
            [time.time(), *ids],
        )
        self.db.commit()
        return cursor.rowcount

    def mark_all_seen(self, source_url: Optional[str] = None) -> int:
        query = "UPDATE items SET seen_at = ? WHERE seen_at IS NULL"
        params: List = [time.time()]
        if source_url:
            query += " AND source_url = ?"
            params.append(source_url)
        cursor = self.db.execute(query, params)
        self.db.commit()
        return cursor.rowcount

    def history(self, limit: int = 20) -> List[Item]:
        rows = self.db.execute(
            "SELECT * FROM items ORDER BY COALESCE(published, first_seen) DESC LIMIT ?",
            (limit,),
        )
        return [self._to_item(r) for r in rows]

    def stats(self) -> dict:
        row = self.db.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN seen_at IS NULL THEN 1 ELSE 0 END) AS unseen,
                      SUM(CASE WHEN seen_at IS NOT NULL THEN 1 ELSE 0 END) AS seen
               FROM items"""
        ).fetchone()
        sources = self.db.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        return {
            "sources": sources,
            "total": row["total"] or 0,
            "unseen": row["unseen"] or 0,
            "seen": row["seen"] or 0,
            # Alias kept because the CLI speaks in "read"/"unread" terms.
            "read": row["seen"] or 0,
            "path": str(self.path),
        }

    @staticmethod
    def _to_item(row: sqlite3.Row) -> Item:
        return Item(
            id=row["id"],
            title=row["title"] or "",
            link=row["link"] or "",
            summary=row["summary"] or "",
            published=row["published"],
            published_raw=row["published_raw"] or "",
            source_url=row["source_url"] or "",
            first_seen=row["first_seen"],
            seen_at=row["seen_at"],
        )


def default_db_path() -> str:
    """Where the store lives unless told otherwise."""
    override = os.environ.get("MOTE_DB")
    if override:
        return override
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "share"
    )
    return os.path.join(base, "mote", "reader.db")


__all__ = [
    "AddResult",
    "Item",
    "Store",
    "clean_summary",
    "default_db_path",
    "format_date",
    "normalize_title",
    "normalize_url",
    "parse_date",
    "title_key",
    "url_key",
]
