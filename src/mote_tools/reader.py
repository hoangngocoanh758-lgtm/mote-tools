"""Incremental reading: track feed sources and surface only new items.

This is the layer that lets a reader run unattended. Point it at a set of
feeds once; each later run fetches them, records what it has seen, and
reports only what is new since last time.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from . import fetch as fetchmod
from . import store as storemod


@dataclass
class SourceResult:
    url: str
    title: str = ""
    ok: bool = False
    error: str = ""
    new_items: List[storemod.Item] = field(default_factory=list)
    duplicate_items: int = 0

    @property
    def total_items(self) -> int:
        return len(self.new_items) + self.duplicate_items


@dataclass
class RunResult:
    results: List[SourceResult] = field(default_factory=list)
    started_at: float = 0.0
    finished_at: float = 0.0

    @property
    def new_items(self) -> List[storemod.Item]:
        collected: List[storemod.Item] = []
        for result in self.results:
            collected.extend(result.new_items)
        return collected

    @property
    def ok_count(self) -> int:
        return sum(1 for r in self.results if r.ok)

    def failed(self) -> List[SourceResult]:
        return [r for r in self.results if not r.ok]


def fetch_source(
    store: storemod.Store,
    url: str,
    timeout: int = 30,
    limit: int = 50,
) -> SourceResult:
    """Fetch one feed and record its items."""
    result = SourceResult(url=url)

    resp = fetchmod.fetch(
        url,
        timeout=timeout,
        accept="application/rss+xml,application/atom+xml,application/xml;q=0.9,text/xml;q=0.9,*/*;q=0.8",
    )
    if not resp.ok:
        result.error = f"http {resp.status}"
        if resp.headers.get("error"):
            result.error += f" ({resp.headers['error']})"
        return result

    feed = fetchmod.parse_feed(resp.html)
    if not feed.items:
        result.error = "no items parsed (the response may not be a feed)"
        return result

    result.ok = True
    result.title = feed.title or url
    source_id = store.add_source(url, feed.title)

    for entry in feed.items[:limit]:
        link = entry.link or ""
        is_new, item = store.add_item(
            title=entry.title,
            link=link,
            summary=storemod.clean_summary(entry.summary),
            published_raw=entry.published,
            source_id=source_id,
            source_url=url,
        )
        if is_new and item is not None:
            result.new_items.append(item)
        else:
            result.duplicate_items += 1

    return result


def run(
    store: storemod.Store,
    urls: Sequence[str],
    timeout: int = 30,
    limit: int = 50,
    mark_seen: bool = False,
) -> RunResult:
    """Fetch every source and collect the items that are new to the store."""
    outcome = RunResult(started_at=time.time())
    for url in urls:
        url = url.strip()
        if not url:
            continue
        outcome.results.append(fetch_source(store, url, timeout=timeout, limit=limit))
    if mark_seen:
        store.mark_all_seen()
    outcome.finished_at = time.time()
    return outcome


def format_briefing(
    outcome: RunResult,
    store: storemod.Store,
    summary_chars: int = 0,
    mark_seen: bool = False,
    limit: int = 0,
) -> str:
    """Render a briefing of everything not yet read.

    "Not yet read" is the right unit here, not "added during this run":
    subscribing fetches and records every item at once, so a run-based
    definition would show nothing on the first briefing and would lose
    items that arrived while a source was briefly unreachable.
    """
    lines: List[str] = []
    items = store.unseen(limit=limit or 10_000)

    if not items:
        lines.append("Nothing new.")
    else:
        lines.append(f"{len(items)} unread item(s).")
        lines.append("")

    by_source: Dict[str, List[storemod.Item]] = {}
    for item in items:
        by_source.setdefault(item.source_url, []).append(item)

    for source_url, source_items in by_source.items():
        source_title = source_url
        for result in outcome.results:
            if result.url == source_url and result.title:
                source_title = result.title
                break
        lines.append(f"## {source_title}")
        lines.append("")
        for item in source_items:
            stamp = storemod.format_date(item.published)
            if stamp:
                lines.append(f"- **{item.title}** — {stamp}")
            else:
                lines.append(f"- **{item.title}**")
            if item.link:
                lines.append(f"  {item.link}")
            if summary_chars and item.summary:
                snippet = " ".join(item.summary.split())[:summary_chars]
                lines.append(f"  > {snippet}")
            lines.append("")

    failed = outcome.failed()
    if failed:
        lines.append("## Failed sources")
        lines.append("")
        for result in failed:
            lines.append(f"- {result.url}: {result.error}")
        lines.append("")

    # Mark as read before reporting the counters, so the numbers shown
    # describe the state after this command rather than before it.
    if mark_seen and items:
        store.mark_seen([item.id for item in items])

    stats = store.stats()
    lines.append(
        f"({stats['total']} known, {stats['unseen']} unread, "
        f"{stats['seen']} read, {stats['sources']} sources)"
    )

    return "\n".join(lines).strip()


__all__ = ["RunResult", "SourceResult", "fetch_source", "format_briefing", "run"]
