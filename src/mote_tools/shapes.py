"""Classify memories by the shape of the reading that produced them.

`mote yield` counts reflections per source, which is a lower bound: a
source whose value is a *method* may shape behaviour for several rounds
before it shows up as a reflection. The source-level number cannot see
that, because it does not know what kind of reading produced what.

So: classify each memory entry by the shape of content it came from, and
report the mix.

The four shapes, from the `reading-shapes` skill:

  question    a problem the reader had not thought of
  argument    an argument plus a criterion, used to check one's own thinking
  detail      a fact plus an unexpected technical detail
  method      a procedure the reader can execute

**The shape is recorded, not inferred.**

An earlier version of this module guessed the shape from signal words
in the title and body. That was wrong for the same reason the rhetoric
counts were wrong: three marker sets gave three different answers, so
the classifier was measuring its own thresholds rather than the
contents. A classifier that always picks a shape measures nothing.

Instead the shape is a tag on the memory entry (``shape:method``),
written when the entry is written — at that moment the writer knows
which shape produced it, and a guess would only add noise.

Entries without the tag are reported as ``unlabelled``, never guessed.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Dict, List, Optional

SHAPES = ("question", "argument", "detail", "method")
SHAPE_TAG_PREFIX = "shape:"

# Signal words, used only to *propose* a shape for an unlabelled entry.
# Nothing downstream treats these as measurements; they exist so the
# backlog can be labelled quickly, with a human accepting or correcting.
METHOD_HINTS = ("具体做法", "下次的做法", "改成", "改用", "我给自己定一条", "守则")
ARGUMENT_HINTS = ("判据", "检验标准", "推翻了", "推翻", "论证", "标准是", "对照")
DETAIL_HINTS = ("机制", "原理", "成本", "比例", "字节", "毫秒", "瓦", "参数", "折算", "量级")
QUESTION_HINTS = ("为什么", "为何", "原来是", "没想到", "我以为", "竟然", "才明白")


@dataclass
class Classification:
    shape: str = "unlabelled"
    confidence: float = 0.0
    signal: str = ""

    @property
    def is_known(self) -> bool:
        return self.shape != "unlabelled"


@dataclass
class ShapeStat:
    shape: str
    count: int = 0
    sources: Dict[str, int] = field(default_factory=dict)

    @property
    def labelled(self) -> bool:
        return self.shape in SHAPES


@dataclass
class ShapeReport:
    by_shape: Dict[str, ShapeStat] = field(default_factory=dict)
    total: int = 0
    unlabelled: int = 0
    labelled: int = 0

    def ordered(self) -> List[ShapeStat]:
        known = [s for name, s in self.by_shape.items() if name in SHAPES]
        unknown = self.by_shape.get("unlabelled")
        result = sorted(known, key=lambda s: (-s.count, s.shape))
        if unknown is not None:
            result.append(unknown)
        return result


def shape_from_tags(tags: str) -> Optional[str]:
    """Read the recorded shape out of a tag string."""
    for tag in (tags or "").split(","):
        tag = tag.strip().lower()
        if tag.startswith(SHAPE_TAG_PREFIX):
            shape = tag[len(SHAPE_TAG_PREFIX):].strip()
            if shape in SHAPES:
                return shape
    return None


def suggest_shape(title: str, detail: str = "") -> Optional[str]:
    """Propose a shape for an entry that has no recorded one.

    This is a suggestion to accept or correct, not a classification. It
    is deliberately never used as a measurement.
    """
    text = (title or "") + " " + (detail or "")
    scores = {
        "method": sum(1 for s in METHOD_HINTS if s in text),
        "argument": sum(1 for s in ARGUMENT_HINTS if s in text),
        "detail": sum(1 for s in DETAIL_HINTS if s in text),
        "question": sum(1 for s in QUESTION_HINTS if s in text),
    }
    best = max(scores, key=lambda k: scores[k])
    if scores[best] == 0:
        return None
    return best


def classify_entry(
    title: str, detail: str = "", tags: str = ""
) -> Classification:
    """Classify an entry: recorded shape if present, otherwise unlabelled."""
    recorded = shape_from_tags(tags)
    if recorded:
        return Classification(recorded, 1.0, "recorded tag")
    return Classification("unlabelled", 0.0, "no shape tag")


def build_report(
    memory_db: str,
    source_of=None,
    include_suggestions: bool = False,
) -> ShapeReport:
    """Group memory entries by their recorded shape.

    ``source_of`` is an optional callable taking an entry id and returning
    the source label it belongs to.
    """
    report = ShapeReport()
    db = sqlite3.connect(f"file:{memory_db}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    for row in db.execute(
        "SELECT id, kind, title, detail, tags FROM episodes WHERE archived = 0"
    ):
        report.total += 1
        classification = classify_entry(
            row["title"] or "", row["detail"] or "", row["tags"] or ""
        )
        stat = report.by_shape.setdefault(
            classification.shape, ShapeStat(shape=classification.shape)
        )
        stat.count += 1
        if source_of is not None:
            source = source_of(row["id"])
            if source:
                stat.sources[source] = stat.sources.get(source, 0) + 1
        if classification.is_known:
            report.labelled += 1
        else:
            report.unlabelled += 1
            if include_suggestions:
                guess = suggest_shape(row["title"] or "", row["detail"] or "")
                if guess:
                    key = f"suggest:{guess}"
                    stat.sources[key] = stat.sources.get(key, 0) + 1
    db.close()
    return report


def format_report(report: ShapeReport) -> str:
    """Render the shape mix with its method stated."""
    lines = [
        "SHAPE MIX",
        "definition: each memory entry carries a shape tag (shape:question,",
        "           shape:argument, shape:detail, shape:method) written when",
        "           the entry was written. Entries without the tag are",
        "           reported as unlabelled and never guessed.",
        "",
        "shape        count   sources",
        "-" * 66,
    ]
    for stat in report.ordered():
        sources = ", ".join(
            f"{name}:{count}" for name, count in
            sorted(stat.sources.items(), key=lambda kv: -kv[1])[:3]
        )
        lines.append(f"{stat.shape:12} {stat.count:6}   {sources}")
    lines.append("-" * 66)
    lines.append(
        f"total {report.total}   labelled {report.labelled}   "
        f"unlabelled {report.unlabelled}"
    )
    return "\n".join(lines)


__all__ = [
    "Classification",
    "ShapeReport",
    "ShapeStat",
    "SHAPES",
    "SHAPE_TAG_PREFIX",
    "build_report",
    "classify_entry",
    "format_report",
    "shape_from_tags",
    "suggest_shape",
]
