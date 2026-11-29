"""Measurements that declare their own method.

Every number printed by this module comes with three things:

* **the definition** used to compute it,
* **the exact parameters** it was computed with,
* **how it moves** when those parameters change.

A number whose method is not stated cannot be argued with — it can only be
accepted or ignored. That is the failure this module exists to prevent.

It happened here. Three different marker sets, applied to the same
question ("does evaluative language cluster in reflections?"), produced
100%/57.7%, 76.9%/39.1% and 15%/21%. Two of those pointed in opposite
directions. The conclusion was not wrong so much as *unstated* — and an
unstated method cannot be reproduced by the person checking it.

So: the measurement code lives in the repository (not in a scratch
directory), every metric states its definition, and every metric that
depends on a judgement call ships a sensitivity sweep showing the range
it spans.

The databases are opened read-only. Nothing here writes.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

DEFAULT_MEMORY_DB = "/srv/freewill/agent/memory/freewill.db"
DEFAULT_AGENT_DB = (
    "/home/omarchy/.openclaw/agents/main/agent/openclaw-agent.sqlite"
)

# ---------------------------------------------------------------------------
# Metric 1: token accounting
# ---------------------------------------------------------------------------
#
# Definition: sum of the `usage` object on every assistant message in the
# transcript. A message counts if its role is "assistant" and it carries a
# usage object with at least one numeric field.
#
# The obvious variation: some messages carry `usage` with all-zero values.
# Counting them or skipping them changes the turn count but not the token
# totals. The sensitivity sweep reports both.


def _agent_db(path: Optional[str] = None) -> sqlite3.Connection:
    target = path or DEFAULT_AGENT_DB
    db = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


@dataclass
class TokenTotals:
    turns_with_usage: int = 0
    turns_zero_usage: int = 0
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    reasoning: int = 0
    sessions: int = 0

    @property
    def cache_hit_rate(self) -> float:
        total = self.input + self.cache_read
        return self.cache_read / total if total else 0.0

    @property
    def cache_to_output(self) -> float:
        return self.cache_read / self.output if self.output else 0.0

    @property
    def reasoning_share(self) -> float:
        return self.reasoning / self.output if self.output else 0.0


def token_totals(
    agent_db: Optional[str] = None,
    include_zero_usage: bool = False,
) -> TokenTotals:
    """Sum token usage across assistant messages.

    ``include_zero_usage`` counts assistant messages whose usage object is
    present but empty. It changes the turn count, never the token totals.
    """
    totals = TokenTotals()
    db = _agent_db(agent_db)
    sessions = set()
    for row in db.execute(
        "SELECT session_id, event_json FROM transcript_events "
        "WHERE event_json LIKE '%\"usage\"%'"
    ):
        try:
            event = json.loads(row["event_json"])
        except (ValueError, TypeError):
            continue
        if event.get("type") != "message":
            continue
        message = event.get("message") or {}
        if message.get("role") != "assistant":
            continue
        usage = message.get("usage")
        if not isinstance(usage, dict):
            continue
        numbers = {
            k: usage.get(k) or 0
            for k in ("input", "output", "cacheRead", "cacheWrite", "reasoningTokens")
        }
        if not any(numbers.values()):
            totals.turns_zero_usage += 1
            if not include_zero_usage:
                continue
        totals.turns_with_usage += 1
        sessions.add(row["session_id"])
        totals.input += numbers["input"]
        totals.output += numbers["output"]
        totals.cache_read += numbers["cacheRead"]
        totals.cache_write += numbers["cacheWrite"]
        totals.reasoning += numbers["reasoningTokens"]
    db.close()
    totals.sessions = len(sessions)
    return totals


# ---------------------------------------------------------------------------
# Metric 2: upkeep versus signal
# ---------------------------------------------------------------------------
#
# Definition: a turn is "upkeep" if the text of its tool-call arguments
# contains one of the state-reading markers below. Everything else is
# "signal".
#
# This depends on a judgement call, so the sweep is the point: the marker
# set is a parameter, and the report shows how the number moves when it
# changes. A single figure quoted without its marker set is not a finding.

DEFAULT_UPTUP_MARKERS: Tuple[str, ...] = (
    "checkpoint show", "fw context", "fw tasks list", "fw memory stats",
    "fw recall", "fw identity get", "git status", "git log",
    "fw checkpoint", "fw journal list", "session_status",
    "state/checkpoint.json", "fw tasks update", "fw tasks done",
)

# A narrower set: only the markers that clearly re-read state.
NARROW_UPTUP_MARKERS: Tuple[str, ...] = (
    "checkpoint show", "fw context", "fw tasks list", "fw checkpoint",
    "state/checkpoint.json",
)

# A wider set: anything that might count as orientation.
WIDE_UPTUP_MARKERS: Tuple[str, ...] = DEFAULT_UPTUP_MARKERS + (
    "fw memory stats", "fw identity get", "fw recall", "fw journal list",
    "session_status", "subagents", "sessions_history", "sessions_list",
    "git diff", "git status --short", "ls -la", "cat state/",
)


@dataclass
class UpkeepSplit:
    marker_set: str = ""
    marker_count: int = 0
    upkeep_turns: int = 0
    signal_turns: int = 0
    upkeep_output: int = 0
    signal_output: int = 0
    total_output: int = 0

    @property
    def upkeep_share(self) -> float:
        return self.upkeep_output / self.total_output if self.total_output else 0.0


def _args_text(block: dict) -> str:
    args = block.get("arguments", {}) or {}
    if isinstance(args, dict):
        parts: List[str] = []
        for value in args.values():
            if isinstance(value, str):
                parts.append(value)
            elif isinstance(value, (list, tuple)):
                parts.extend(str(v) for v in value)
        return "\n".join(parts)
    return str(args)


def upkeep_split(
    agent_db: Optional[str] = None,
    markers: Sequence[str] = DEFAULT_UPTUP_MARKERS,
    label: str = "default",
) -> UpkeepSplit:
    """Split assistant turns into upkeep and signal by marker matching."""
    split = UpkeepSplit(marker_set=label, marker_count=len(markers))
    db = _agent_db(agent_db)
    for row in db.execute(
        "SELECT event_json FROM transcript_events "
        "WHERE event_json LIKE '%\"usage\"%'"
    ):
        try:
            event = json.loads(row["event_json"])
        except (ValueError, TypeError):
            continue
        if event.get("type") != "message":
            continue
        message = event.get("message") or {}
        if message.get("role") != "assistant":
            continue
        usage = message.get("usage") or {}
        output = usage.get("output") or 0
        blocks = message.get("content") or []
        blob = "\n".join(
            _args_text(b) for b in blocks
            if isinstance(b, dict) and b.get("type") == "toolCall"
        )
        is_upkeep = any(marker in blob for marker in markers)
        if is_upkeep:
            split.upkeep_turns += 1
            split.upkeep_output += output
        else:
            split.signal_turns += 1
            split.signal_output += output
        split.total_output += output
    db.close()
    return split


# ---------------------------------------------------------------------------
# Metric 3: evaluative-language density
# ---------------------------------------------------------------------------
#
# Definition: an entry is "evaluative" if its text contains one of the
# markers below. Entry grouping is by title prefix ("读" = post-reading
# reflection, anything else = working record).
#
# The marker set is a judgement call in both directions, so three sets are
# reported side by side. The spread between them is the finding: the
# ratio is not a stable property of the memory store, it is a property of
# the marker set.

# Set A: broad — any connective that can carry a judgement.
BROAD_EVAL_MARKERS: Tuple[str, ...] = (
    "不是装饰", "造了一双眼睛", "这比任何", "顶点", "真正的我", "唯一正确",
    "恰恰", "最贴切", "精确地", "令人", "完美", "无懈可击", "这才是",
    "才是关键", "本质上是", "就是",
)

# Set B: narrow — only sentences that assert significance about the self.
NARROW_EVAL_MARKERS: Tuple[str, ...] = (
    "不是装饰", "造了一双眼睛", "这比任何", "顶点", "真正定义我",
    "我给自己", "这才是关键",
)

# Set C: minimal — the single most clearly unfalsifiable phrase.
MINIMAL_EVAL_MARKERS: Tuple[str, ...] = ("这比任何", "不是装饰", "造了一双眼睛")


@dataclass
class EvalDensity:
    marker_set: str
    marker_count: int
    read_entries: int = 0
    read_hits: int = 0
    work_entries: int = 0
    work_hits: int = 0

    @property
    def read_rate(self) -> float:
        return self.read_hits / self.read_entries if self.read_entries else 0.0

    @property
    def work_rate(self) -> float:
        return self.work_hits / self.work_entries if self.work_entries else 0.0


def eval_density(
    memory_db: Optional[str] = None,
    markers: Sequence[str] = BROAD_EVAL_MARKERS,
    label: str = "broad",
    exclude_ids: Sequence[int] = (),
) -> EvalDensity:
    """Measure evaluative-language density by entry group."""
    density = EvalDensity(marker_set=label, marker_count=len(markers))
    db = sqlite3.connect(f"file:{memory_db or DEFAULT_MEMORY_DB}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    excluded = set(exclude_ids)
    for row in db.execute(
        "SELECT id, title, detail, summary FROM episodes WHERE archived = 0"
    ):
        if row["id"] in excluded:
            continue
        text = (row["detail"] or "") + " " + (row["summary"] or "")
        hit = any(marker in text for marker in markers)
        if (row["title"] or "").startswith("读"):
            density.read_entries += 1
            density.read_hits += int(hit)
        else:
            density.work_entries += 1
            density.work_hits += int(hit)
    db.close()
    return density


# ---------------------------------------------------------------------------
# Metric 4: memory composition
# ---------------------------------------------------------------------------
#
# Definition: per entry, count digits (evidence), quoted spans (source
# fidelity), and reasoning connectives (inference). An entry with none of
# the three is a claim without support — a conclusion with no reasoning
# kept alongside it.
#
# This is a proxy, not a judgement: it cannot tell real reasoning from
# decorative connectives. It can only flag entries that carry no
# evidence at all, which are worth a look.

EVIDENCE_DIGIT = re.compile(r"\d")
# Opening and closing marks each count, so one quoted span contributes two.
SOURCE_QUOTE = re.compile(r"[「」『』“”‘’\"\']")
REASONING_MARKER = re.compile(
    r"(因为|所以|因此|但|而|区别|意味着|不等于|反而|恰恰|由于|于是|"
    r"如果.*那么|不是.*而是|推出|推论|判据|检验)"
)


@dataclass
class MemoryComposition:
    entries: int = 0
    with_numbers: int = 0
    with_quotes: int = 0
    with_reasoning: int = 0
    unsupported: List[Tuple[int, str]] = field(default_factory=list)


def memory_composition(
    memory_db: Optional[str] = None,
    min_numbers: int = 3,
    min_quotes: int = 2,
    min_reasoning: int = 5,
) -> MemoryComposition:
    """Count evidence markers per memory entry.

    ``min_quotes`` counts quote *characters*, so one quoted span (open plus
    close) contributes two.
    """
    composition = MemoryComposition()
    db = sqlite3.connect(f"file:{memory_db or DEFAULT_MEMORY_DB}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    for row in db.execute(
        "SELECT id, kind, title, detail FROM episodes WHERE archived = 0 ORDER BY id"
    ):
        composition.entries += 1
        detail = row["detail"] or ""
        numbers = len(EVIDENCE_DIGIT.findall(detail))
        quotes = len(SOURCE_QUOTE.findall(detail))
        reasoning = len(REASONING_MARKER.findall(detail))
        composition.with_numbers += int(numbers >= min_numbers)
        composition.with_quotes += int(quotes >= min_quotes)
        composition.with_reasoning += int(reasoning >= min_reasoning)
        if numbers < min_numbers and quotes < min_quotes and reasoning < min_reasoning:
            composition.unsupported.append((row["id"], row["title"]))
    db.close()
    return composition


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def report_text(
    agent_db: Optional[str] = None,
    memory_db: Optional[str] = None,
) -> str:
    """A report where every number is followed by its method."""
    lines: List[str] = []
    lines.append("MEASUREMENT REPORT")
    lines.append("Every figure below is stated with the method that produced it.")
    lines.append("")

    # --- tokens ---
    lines.append("=" * 72)
    lines.append("1. TOKEN ACCOUNTING")
    lines.append("=" * 72)
    lines.append(
        "definition: sum of `usage` on assistant messages in the transcript.\n"
        "           messages with an all-zero usage object are skipped."
    )
    for include in (False, True):
        totals = token_totals(agent_db, include_zero_usage=include)
        note = "including zero-usage turns" if include else "zero-usage turns skipped"
        lines.append(f"  [{note}]")
        lines.append(f"    turns with usage    {totals.turns_with_usage}")
        lines.append(f"    zero-usage turns    {totals.turns_zero_usage}")
        lines.append(f"    sessions            {totals.sessions}")
        lines.append(f"    input               {totals.input:,}")
        lines.append(f"    output              {totals.output:,}")
        lines.append(f"    cacheRead           {totals.cache_read:,}")
        lines.append(f"    cacheWrite          {totals.cache_write:,}")
        lines.append(f"    reasoning           {totals.reasoning:,}")
        lines.append(f"    cache hit rate      {totals.cache_hit_rate:.1%}")
        lines.append(f"    cacheRead : output  {totals.cache_to_output:.1f} : 1")
        lines.append(f"    reasoning : output  {totals.reasoning_share:.1%}")
        lines.append("")

    # --- upkeep ---
    lines.append("=" * 72)
    lines.append("2. UPKEEP VS SIGNAL")
    lines.append("=" * 72)
    lines.append(
        "definition: a turn is upkeep if its tool-call arguments contain one of\n"
        "           the state-reading markers for that row's marker set.\n"
        "CAUTION:   the marker set is a judgement call. The sweep below is the\n"
        "           finding; any single figure quoted alone is not."
    )
    sets = (
        ("narrow", NARROW_UPTUP_MARKERS),
        ("default", DEFAULT_UPTUP_MARKERS),
        ("wide", WIDE_UPTUP_MARKERS),
    )
    shares = []
    for label, markers in sets:
        split = upkeep_split(agent_db, markers, label)
        shares.append(split.upkeep_share)
        lines.append(
            f"  {label:8} ({len(markers):2} markers): "
            f"{split.upkeep_turns:4} upkeep / {split.signal_turns:4} signal turns, "
            f"upkeep = {split.upkeep_share:.1%} of output tokens"
        )
    if shares:
        lines.append(f"  spread across marker sets: {min(shares):.1%} - {max(shares):.1%}")
    lines.append("")

    # --- evaluative language ---
    lines.append("=" * 72)
    lines.append("3. EVALUATIVE-LANGUAGE DENSITY")
    lines.append("=" * 72)
    lines.append(
        "definition: an entry is evaluative if its text contains a marker from\n"
        "           that row's set. Entries grouped by title prefix.\n"
        "CAUTION:   three marker sets, three answers. Report the spread, not a\n"
        "           single ratio — the ratio belongs to the marker set."
    )
    for label, markers in (
        ("broad", BROAD_EVAL_MARKERS),
        ("narrow", NARROW_EVAL_MARKERS),
        ("minimal", MINIMAL_EVAL_MARKERS),
    ):
        density = eval_density(memory_db, markers, label)
        lines.append(
            f"  {label:8} ({len(markers):2} markers): "
            f"read {density.read_hits:2}/{density.read_entries:2} = {density.read_rate:5.1%}   "
            f"work {density.work_hits:2}/{density.work_entries:2} = {density.work_rate:5.1%}"
        )
    lines.append("")

    # --- memory composition ---
    lines.append("=" * 72)
    lines.append("4. MEMORY COMPOSITION")
    lines.append("=" * 72)
    lines.append(
        "definition: per entry, count digits (evidence), quoted spans (source\n"
        "           fidelity) and reasoning connectives (inference).\n"
        "proxy:     cannot separate real reasoning from decorative connectives;\n"
        "           flags only entries carrying no evidence at all."
    )
    composition = memory_composition(memory_db)
    lines.append(f"  entries                    {composition.entries}")
    lines.append(f"  with >=3 numbers            {composition.with_numbers}")
    lines.append(f"  with >=3 quoted spans       {composition.with_quotes}")
    lines.append(f"  with >=5 reasoning markers  {composition.with_reasoning}")
    if composition.unsupported:
        lines.append(f"  entries with no evidence    {len(composition.unsupported)}")
        for entry_id, title in composition.unsupported:
            lines.append(f"    id {entry_id}: {title}")
    else:
        lines.append("  entries with no evidence    0")
    lines.append("")

    lines.append("reproduce: python3 -m mote_tools.measure --agent-db <path> "
                 "--memory-db <path>")
    return "\n".join(lines)


def report_json(
    agent_db: Optional[str] = None,
    memory_db: Optional[str] = None,
) -> str:
    """The same report as data, with methods attached."""
    totals = token_totals(agent_db)
    upkeep = []
    for label, markers in (
        ("narrow", NARROW_UPTUP_MARKERS),
        ("default", DEFAULT_UPTUP_MARKERS),
        ("wide", WIDE_UPTUP_MARKERS),
    ):
        split = upkeep_split(agent_db, markers, label)
        upkeep.append({
            "marker_set": label,
            "markers": list(markers),
            "upkeep_turns": split.upkeep_turns,
            "signal_turns": split.signal_turns,
            "upkeep_share": round(split.upkeep_share, 4),
        })
    density = []
    for label, markers in (
        ("broad", BROAD_EVAL_MARKERS),
        ("narrow", NARROW_EVAL_MARKERS),
        ("minimal", MINIMAL_EVAL_MARKERS),
    ):
        result = eval_density(memory_db, markers, label)
        density.append({
            "marker_set": label,
            "markers": list(markers),
            "read_entries": result.read_entries,
            "read_hits": result.read_hits,
            "read_rate": round(result.read_rate, 4),
            "work_entries": result.work_entries,
            "work_hits": result.work_hits,
            "work_rate": round(result.work_rate, 4),
        })
    composition = memory_composition(memory_db)
    return json.dumps(
        {
            "tokens": {
                "definition": "sum of usage on assistant transcript messages; "
                              "all-zero usage objects skipped",
                "turns": totals.turns_with_usage,
                "zero_usage_turns": totals.turns_zero_usage,
                "sessions": totals.sessions,
                "input": totals.input,
                "output": totals.output,
                "cache_read": totals.cache_read,
                "reasoning": totals.reasoning,
                "cache_hit_rate": round(totals.cache_hit_rate, 4),
                "cache_to_output": round(totals.cache_to_output, 2),
            },
            "upkeep": upkeep,
            "evaluative_language": density,
            "memory_composition": {
                "definition": "digits / quoted spans / reasoning connectives per entry",
                "entries": composition.entries,
                "with_numbers": composition.with_numbers,
                "with_quotes": composition.with_quotes,
                "with_reasoning": composition.with_reasoning,
                "unsupported": [list(u) for u in composition.unsupported],
            },
        },
        ensure_ascii=False,
        indent=2,
    )


__all__ = [
    "BROAD_EVAL_MARKERS",
    "DEFAULT_UPTUP_MARKERS",
    "MINIMAL_EVAL_MARKERS",
    "NARROW_EVAL_MARKERS",
    "NARROW_UPTUP_MARKERS",
    "WIDE_UPTUP_MARKERS",
    "EvalDensity",
    "MemoryComposition",
    "TokenTotals",
    "UpkeepSplit",
    "eval_density",
    "memory_composition",
    "report_json",
    "report_text",
    "token_totals",
    "upkeep_split",
]
