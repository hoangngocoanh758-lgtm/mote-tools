"""Save what was read: an archive of articles, and drafts for memory.

Design principle: **reading must not decide what is worth remembering.**

A tool that dumps every article into long-term memory dilutes the signal
until the memory holds more raw material than thought. The valuable thing
about a memory entry is the part a reader wrote themselves: why it
mattered, what it changed.

So this module does two deliberately separate things:

* **Archive** — the extracted article, verbatim, as a markdown file with
  frontmatter (url, title, date, source). Cheap, reversible, and it keeps
  the raw material available for later distillation.
* **Draft** — a prepared memory entry that still needs the reader's own
  words. It is written to a draft file, never directly into the memory
  database, so importing it is a separate, deliberate act.

The bridge to the `fw` memory tool is optional and lives in `cli.py`.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

FRONTMATTER_KEYS = ("title", "url", "source", "fetched", "published")


def default_archive_dir() -> Path:
    """Where saved articles live unless told otherwise."""
    override = os.environ.get("MOTE_ARCHIVE")
    if override:
        return Path(override)
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "share"
    )
    return Path(base) / "mote" / "reading"


def default_draft_dir() -> Path:
    """Where memory drafts live unless told otherwise."""
    override = os.environ.get("MOTE_DRAFTS")
    if override:
        return Path(override)
    return default_archive_dir().parent / "drafts"


def slugify(text: str, max_length: int = 60) -> str:
    """A filesystem-safe name that still looks like the title."""
    if not text:
        return "untitled"
    # Keep CJK and other word characters; they make fine filenames.
    cleaned = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE)
    cleaned = re.sub(r"[\s_]+", "-", cleaned.strip())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    if not cleaned:
        cleaned = "untitled"
    return cleaned[:max_length].strip("-") or "untitled"


def _yaml_escape(value: str) -> str:
    """Quote a value so YAML parses it back unchanged."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    escaped = escaped.replace("\n", " ").strip()
    return f'"{escaped}"'


@dataclass
class SavedArticle:
    path: Path
    title: str
    url: str
    chars: int


@dataclass
class Draft:
    path: Path
    title: str
    url: str
    kind: str = "knowledge"
    importance: int = 3
    tags: List[str] = field(default_factory=list)


def archive(
    title: str,
    url: str,
    body: str,
    source: str = "",
    published: str = "",
    directory: Optional[Path] = None,
) -> SavedArticle:
    """Write an article to the reading archive as a markdown file."""
    target_dir = Path(directory) if directory else default_archive_dir()
    target_dir.mkdir(parents=True, exist_ok=True)

    fetched = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    name = f"{fetched[:10]}-{slugify(title)}.md"
    path = target_dir / name

    front = ["---"]
    front.append(f"title: {_yaml_escape(title)}")
    front.append(f"url: {_yaml_escape(url)}")
    if source:
        front.append(f"source: {_yaml_escape(source)}")
    if published:
        front.append(f"published: {_yaml_escape(published)}")
    front.append(f"fetched: {_yaml_escape(fetched)}")
    front.append("---")

    content = "\n".join(front) + "\n\n" + body.strip() + "\n"
    path.write_text(content, encoding="utf-8")
    return SavedArticle(
        path=path, title=title, url=url, chars=len(body)
    )


def draft_memory(
    title: str,
    url: str,
    body: str,
    thought: str = "",
    kind: str = "knowledge",
    importance: int = 3,
    tags: Optional[List[str]] = None,
    directory: Optional[Path] = None,
) -> Draft:
    """Write a memory entry draft that still needs the reader's own words.

    The draft holds the source text so it can be quoted later, but the
    ``thought`` field is deliberately left for the reader: a memory entry
    whose insight was written by the tool is worth very little.
    """
    target_dir = Path(directory) if directory else default_draft_dir()
    target_dir.mkdir(parents=True, exist_ok=True)

    name = f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{slugify(title)}.md"
    path = target_dir / name

    tag_list = tags or []
    lines = [
        "---",
        f"title: {_yaml_escape(title)}",
        f"url: {_yaml_escape(url)}",
        f"kind: {_yaml_escape(kind)}",
        f"importance: {importance}",
        f"tags: {_yaml_escape(','.join(tag_list))}",
        f"created: {_yaml_escape(datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))}",
        "---",
        "",
        "## thought",
        "",
        thought.strip() or "(write what mattered about this, in your own words)",
        "",
        "## source",
        "",
        body.strip()[:4000],
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return Draft(
        path=path, title=title, url=url, kind=kind,
        importance=importance, tags=tag_list,
    )


def list_drafts(directory: Optional[Path] = None) -> List[Path]:
    """All pending drafts, oldest first."""
    target_dir = Path(directory) if directory else default_draft_dir()
    if not target_dir.exists():
        return []
    return sorted(target_dir.glob("*.md"))


def read_draft(path: Path) -> dict:
    """Parse a draft file back into its fields."""
    text = path.read_text(encoding="utf-8")
    fields = {}
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].splitlines():
                if ":" not in line:
                    continue
                key, _, value = line.partition(":")
                value = value.strip()
                if value.startswith('"') and value.endswith('"'):
                    value = value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
                fields[key.strip()] = value
    thought = ""
    if "## thought" in text:
        after = text.split("## thought", 1)[1]
        if "## source" in after:
            after = after.split("## source", 1)[0]
        thought = after.strip()
    fields["thought"] = thought
    fields["path"] = str(path)
    return fields


def drafts_as_json(directory: Optional[Path] = None) -> str:
    """Every pending draft as a JSON list."""
    return json.dumps(
        [read_draft(path) for path in list_drafts(directory)],
        ensure_ascii=False,
        indent=2,
    )


__all__ = [
    "Draft",
    "SavedArticle",
    "archive",
    "default_archive_dir",
    "default_draft_dir",
    "draft_memory",
    "drafts_as_json",
    "list_drafts",
    "read_draft",
    "slugify",
]
