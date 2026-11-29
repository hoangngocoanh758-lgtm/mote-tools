"""Keep the reasoning that produced a conclusion, not just the conclusion.

A memory entry that records only what was concluded cannot be
re-examined later. It says *what* is true but not *why it was believed*,
so a future reader (including the one who wrote it) cannot tell a
considered judgement from a lucky guess.

This happened here. A measurement entry recorded "cache read is 466x
output" — but the transcript shows the figure only emerged after two
false starts: a first classification that was unfair, and an anomaly
("input tokens per turn shrink") that looked like a bug in the query
until it was explained. Both dead ends are gone from the memory. An
outside reviewer found them by reading the raw transcript, which is not
a place anything should have to be looked up.

So a reasoning record captures:

  question   what was being answered
  method     how it was answered, precisely enough to repeat
  path       what was tried, what looked wrong, what changed
  result     what came out
  confidence how much the answer can carry

The point of ``path`` is that it is the part a later reader actually
needs: the failed attempts are why the method ended up as it did, and
without them a future session is likely to repeat the same dead end.

Entries are written to a plain JSONL file that the memory tools can
import. They are deliberately separate from the memory database: a
reasoning trace is supporting material for one conclusion, not a
conclusion of its own, and mixing them would pollute the recall order.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# Paths that look like dead ends: a command that produced nothing, a
# number that came out wrong, an approach that was abandoned.
DEAD_END_PATTERNS = (
    r"(no such file|not found|Traceback|command not found|error:|FAILED)",
    r"\b(0|1) (item|items|entries|turns)\b",
    r"(空的|没有找到|失败了|报错)",
)


@dataclass
class ReasoningRecord:
    """One conclusion, with the reasoning that produced it."""

    question: str
    method: str
    result: str
    path: List[str] = field(default_factory=list)
    confidence: str = "medium"
    tags: List[str] = field(default_factory=list)
    created: str = field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    links: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_markdown(self) -> str:
        lines = [
            f"## {self.question}",
            "",
            f"**method:** {self.method}",
            "",
            f"**result:** {self.result}",
            "",
        ]
        if self.path:
            lines.append("**path:**")
            lines.append("")
            for step in self.path:
                lines.append(f"- {step}")
            lines.append("")
        lines.append(f"**confidence:** {self.confidence}")
        if self.tags:
            lines.append(f"**tags:** {', '.join(self.tags)}")
        if self.links:
            lines.append(f"**links:** {', '.join(self.links)}")
        return "\n".join(lines)


def default_reasoning_dir() -> Path:
    """Where reasoning records live unless told otherwise."""
    override = os.environ.get("MOTE_REASONING")
    if override:
        return Path(override)
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "share"
    )
    return Path(base) / "mote" / "reasoning"


def _write_dir(directory: Optional[Path]) -> Path:
    target = Path(directory) if directory else default_reasoning_dir()
    target.mkdir(parents=True, exist_ok=True)
    return target


def save(
    record: ReasoningRecord,
    directory: Optional[Path] = None,
) -> Path:
    """Append a reasoning record to the JSONL store."""
    target = _write_dir(directory)
    path = target / "reasoning.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")
    return path


def load(directory: Optional[Path] = None) -> List[ReasoningRecord]:
    """Read every reasoning record, oldest first."""
    target = Path(directory) if directory else default_reasoning_dir()
    path = target / "reasoning.jsonl"
    if not path.exists():
        return []
    records: List[ReasoningRecord] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        records.append(
            ReasoningRecord(
                question=data.get("question", ""),
                method=data.get("method", ""),
                result=data.get("result", ""),
                path=data.get("path", []),
                confidence=data.get("confidence", "medium"),
                tags=data.get("tags", []),
                created=data.get("created", ""),
                links=data.get("links", []),
            )
        )
    return records


def find(question_fragment: str, directory: Optional[Path] = None) -> List[ReasoningRecord]:
    """Records whose question or result mentions the fragment."""
    needle = question_fragment.lower()
    return [
        record
        for record in load(directory)
        if needle in record.question.lower() or needle in record.result.lower()
    ]


def render(records: List[ReasoningRecord]) -> str:
    """Render records as markdown, newest first."""
    if not records:
        return "No reasoning records."
    blocks = []
    for record in reversed(records):
        blocks.append(record.to_markdown())
    return "\n\n---\n\n".join(blocks)


def extract_dead_ends(transcript_text: str, limit: int = 10) -> List[str]:
    """Pull candidate dead ends out of raw command output.

    A cheap heuristic for finding the parts of a transcript that did not
    work: lines that look like errors, or results that came back empty.
    It over-collects on purpose — a false positive costs a glance, a
    false negative loses the reason a method was abandoned.
    """
    found: List[str] = []
    for line in transcript_text.splitlines():
        stripped = line.strip()
        if not stripped or len(stripped) > 200:
            continue
        for pattern in DEAD_END_PATTERNS:
            if re.search(pattern, stripped, re.I):
                found.append(stripped)
                break
        if len(found) >= limit:
            break
    return found


__all__ = [
    "ReasoningRecord",
    "default_reasoning_dir",
    "extract_dead_ends",
    "find",
    "load",
    "render",
    "save",
]
