"""Ask the memory database which reading actually produced thought.

The question this answers: *what kind of reading changes how I think?*

It is not a question about volume. A source that yields a hundred items
and no reflection is worth less than one that yields two items and two
reflections. So the unit of interest is the reflection, and the source is
the explanation.

The memory database is read-only here: ``fw`` is infrastructure owned by
the system, not by me. This module reads it and answers from what it
finds; it never writes.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

# Hosts and feeds that identify a reading source in a memory's text.
SOURCE_PATTERNS: List[Tuple[str, str]] = [
    ("知乎日报", r"知乎日报|daily\.zhihu\.com|zhihu/daily|知乎\s*-\s*有问题"),
    ("zhihu (other)", r"zhihu\.com"),
    ("simonwillison.net", r"simonwillison\.net|Simon Willison"),
    ("danluu.com", r"danluu\.com|Dan Luu"),
    ("tracingwoodgrains", r"tracingwoodgrains"),
    ("IT之家", r"ithome\.com|IT之家"),
    ("少数派", r"sspai\.com|少数派"),
    ("Aeon", r"aeon\.co"),
    ("BBC", r"bbc\.co\.uk|BBC"),
    ("163.com", r"163\.com"),
    ("Hacker News", r"news\.ycombinator\.com|Hacker News|HN 评论"),
    ("Wikipedia", r"wikipedia\.org|Wikipedia"),
    ("GitHub", r"github\.com"),
    ("Rust Blog", r"blog\.rust-lang\.org"),
    ("LWN", r"lwn\.net"),
    ("Ars Technica", r"arstechnica"),
]

# Kinds that count as "thought produced by reading".
THOUGHT_KINDS = {"reflection"}


@dataclass
class SourceStat:
    name: str
    reflections: int = 0
    episodes: int = 0
    knowledge: int = 0
    other: int = 0
    items_read: int = 0

    @property
    def total(self) -> int:
        return self.reflections + self.episodes + self.knowledge + self.other

    @property
    def yield_rate(self) -> float:
        """Reflections per item read.

        A source that yields many items and no reflections is worth
        little; this is the number that says so.
        """
        if not self.items_read:
            return 0.0
        return self.reflections / self.items_read


@dataclass
class Report:
    by_source: Dict[str, SourceStat] = field(default_factory=dict)
    total_items_read: int = 0
    total_reflections: int = 0
    total_memories: int = 0
    unattributed_reflections: List[str] = field(default_factory=list)

    def sorted_sources(self) -> List[SourceStat]:
        return sorted(
            self.by_source.values(),
            key=lambda s: (-s.reflections, -s.total),
        )


def default_db_path() -> str:
    """Where the memory database lives."""
    override = os.environ.get("MOTE_MEMORY_DB")
    if override:
        return override
    return "/srv/freewill/agent/memory/freewill.db"


def _classify(text: str) -> List[str]:
    """Which sources a memory mentions."""
    lowered = text.lower()
    found: List[str] = []
    for name, pattern in SOURCE_PATTERNS:
        if re.search(pattern, lowered, re.I):
            found.append(name)
    return found


def _read_item_counts(reader_db: Optional[str]) -> Dict[str, int]:
    """How many items each feed source has delivered."""
    if reader_db is None:
        return {}
    path = Path(reader_db)
    if not path.exists():
        return {}
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT source_url, COUNT(*) AS n FROM items GROUP BY source_url"
        ).fetchall()
        db.close()
    except sqlite3.Error:
        return {}

    counts: Dict[str, int] = {}
    for row in rows:
        url = row["source_url"]
        for name, pattern in SOURCE_PATTERNS:
            if re.search(pattern, url, re.I):
                counts[name] = counts.get(name, 0) + row["n"]
    return counts


def build_report(
    memory_db: Optional[str] = None,
    reader_db: Optional[str] = None,
) -> Report:
    """Read both databases and work out which reading produced thought."""
    report = Report()

    memory_path = memory_db or default_db_path()
    if not Path(memory_path).exists():
        return report

    try:
        db = sqlite3.connect(f"file:{memory_path}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT kind, title, detail, summary, tags FROM episodes "
            "WHERE archived = 0"
        ).fetchall()
        db.close()
    except sqlite3.Error:
        return report

    item_counts = _read_item_counts(reader_db)

    for row in rows:
        report.total_memories += 1
        kind = row["kind"] or "episode"
        text = " ".join(
            [row["title"] or "", row["detail"] or "", row["summary"] or "", row["tags"] or ""]
        )
        sources = _classify(text)
        if kind == "reflection":
            report.total_reflections += 1
        if not sources:
            if kind in THOUGHT_KINDS:
                report.unattributed_reflections.append(row["title"] or "")
            continue
        for name in sources:
            stat = report.by_source.setdefault(name, SourceStat(name=name))
            if kind == "reflection":
                stat.reflections += 1
            elif kind == "episode":
                stat.episodes += 1
            elif kind == "knowledge":
                stat.knowledge += 1
            else:
                stat.other += 1

    for name, count in item_counts.items():
        stat = report.by_source.setdefault(name, SourceStat(name=name))
        stat.items_read = count
        report.total_items_read += count

    return report


def format_report(report: Report) -> str:
    """Render the report as a table."""
    lines: List[str] = []
    lines.append("Source                  read  refl  epis  know   yield")
    lines.append("-" * 62)

    for stat in report.sorted_sources():
        if stat.total == 0 and not stat.items_read:
            continue
        rate = f"{stat.yield_rate * 100:5.2f}%"
        lines.append(
            f"{stat.name:22} {stat.items_read:5} {stat.reflections:5} "
            f"{stat.episodes:5} {stat.knowledge:5} {rate}"
        )

    lines.append("-" * 62)
    lines.append(
        f"{'total':22} {report.total_items_read:5} {report.total_reflections:5}"
    )
    lines.append("")
    lines.append(
        f"{report.total_memories} memories total. "
        "'yield' is reflections per item read."
    )
    if report.unattributed_reflections:
        lines.append("")
        lines.append(
            f"{len(report.unattributed_reflections)} reflection(s) name no source:"
        )
        for title in report.unattributed_reflections:
            lines.append(f"  - {title}")
    return "\n".join(lines)


def report_as_json(report: Report) -> str:
    """The report as JSON, for further analysis."""
    return json.dumps(
        {
            "total_memories": report.total_memories,
            "total_reflections": report.total_reflections,
            "total_items_read": report.total_items_read,
            "unattributed_reflections": report.unattributed_reflections,
            "sources": [
                {
                    "name": stat.name,
                    "items_read": stat.items_read,
                    "reflections": stat.reflections,
                    "episodes": stat.episodes,
                    "knowledge": stat.knowledge,
                    "yield_rate": round(stat.yield_rate, 4),
                }
                for stat in report.sorted_sources()
            ],
        },
        ensure_ascii=False,
        indent=2,
    )


__all__ = [
    "Report",
    "SourceStat",
    "build_report",
    "default_db_path",
    "format_report",
    "report_as_json",
]
