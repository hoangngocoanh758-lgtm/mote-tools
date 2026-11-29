"""Tests for the measurement module.

The point of these tests is not just that the numbers are right. It is
that a number cannot be produced without its method attached: every
metric that depends on a judgement call ships a sweep, and the sweep is
what gets asserted.
"""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mote_tools import measure  # noqa: E402


def make_agent_db(path, turns):
    """Build a transcript database with the given assistant turns.

    Each turn is (output_tokens, cache_read, args_text).
    """
    db = sqlite3.connect(str(path))
    db.execute(
        """CREATE TABLE transcript_events (
               session_id TEXT, seq INTEGER, event_json TEXT, created_at INTEGER)"""
    )
    for index, (output, cache_read, args_text) in enumerate(turns):
        event = {
            "type": "message",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "toolCall", "name": "exec",
                     "arguments": {"command": args_text}}
                ],
                "usage": {
                    "input": 100, "output": output, "cacheRead": cache_read,
                    "cacheWrite": 0, "reasoningTokens": 10,
                },
            },
        }
        db.execute(
            "INSERT INTO transcript_events (session_id, seq, event_json, created_at)"
            " VALUES (?, ?, ?, ?)",
            ("s1", index, json.dumps(event), index),
        )
    db.commit()
    db.close()


def make_memory_db(path, entries):
    db = sqlite3.connect(str(path))
    db.execute(
        """CREATE TABLE episodes (
               id INTEGER PRIMARY KEY, ts TEXT, kind TEXT, title TEXT,
               detail TEXT, importance INTEGER, tags TEXT, archived INTEGER,
               hash TEXT, summary TEXT, source TEXT, archived_at TEXT)"""
    )
    for entry_id, kind, title, detail in entries:
        db.execute(
            "INSERT INTO episodes (id, ts, kind, title, detail, importance,"
            " tags, archived, summary) VALUES (?, 't', ?, ?, ?, 3, '', 0, '')",
            (entry_id, kind, title, detail),
        )
    db.commit()
    db.close()


class TestTokenTotals(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = self.tmp / "agent.db"

    def test_sums_usage(self):
        make_agent_db(self.db, [(100, 1000, "ls"), (200, 2000, "cat x")])
        totals = measure.token_totals(str(self.db))
        self.assertEqual(totals.output, 300)
        self.assertEqual(totals.cache_read, 3000)
        self.assertEqual(totals.turns_with_usage, 2)

    def test_zero_usage_turns_are_counted_separately(self):
        db = sqlite3.connect(str(self.db))
        db.execute(
            """CREATE TABLE transcript_events (
                   session_id TEXT, seq INTEGER, event_json TEXT,
                   created_at INTEGER)"""
        )
        event = {
            "type": "message",
            "message": {"role": "assistant", "content": [],
                        "usage": {"input": 0, "output": 0}},
        }
        db.execute(
            "INSERT INTO transcript_events VALUES ('s1', 0, ?, 0)",
            (json.dumps(event),),
        )
        db.commit()
        db.close()

        skipped = measure.token_totals(str(self.db))
        self.assertEqual(skipped.turns_with_usage, 0)
        self.assertEqual(skipped.turns_zero_usage, 1)

        included = measure.token_totals(str(self.db), include_zero_usage=True)
        self.assertEqual(included.turns_with_usage, 1)
        # Token totals must not move; only the turn count does.
        self.assertEqual(skipped.output, included.output)

    def test_ratios(self):
        make_agent_db(self.db, [(100, 1000, "ls")])
        totals = measure.token_totals(str(self.db))
        self.assertAlmostEqual(totals.cache_hit_rate, 1000 / 1100)
        self.assertAlmostEqual(totals.cache_to_output, 10.0)


class TestUpkeepSplit(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = self.tmp / "agent.db"

    def test_marker_decides_the_bucket(self):
        make_agent_db(self.db, [
            (100, 0, "fw context"),
            (100, 0, "python3 -m mote_tools.cli read https://x"),
        ])
        split = measure.upkeep_split(str(self.db), ("fw context",), "t")
        self.assertEqual(split.upkeep_turns, 1)
        self.assertEqual(split.signal_turns, 1)
        self.assertAlmostEqual(split.upkeep_share, 0.5)

    def test_wider_marker_set_captures_more(self):
        turns = [
            (100, 0, "fw context"),
            (100, 0, "git status"),
            (100, 0, "python3 script.py"),
        ]
        make_agent_db(self.db, turns)
        narrow = measure.upkeep_split(str(self.db), ("fw context",), "n")
        wide = measure.upkeep_split(
            str(self.db), ("fw context", "git status"), "w"
        )
        self.assertEqual(narrow.upkeep_turns, 1)
        self.assertEqual(wide.upkeep_turns, 2)

    def test_sweep_reveals_the_spread(self):
        """The point of the sweep: one figure is not a finding."""
        make_agent_db(self.db, [
            (100, 0, "fw context"),
            (100, 0, "git status"),
            (100, 0, "ls -la"),
            (700, 0, "real work"),
        ])
        narrow = measure.upkeep_split(
            str(self.db), measure.NARROW_UPTUP_MARKERS, "narrow"
        )
        wide = measure.upkeep_split(
            str(self.db), measure.WIDE_UPTUP_MARKERS, "wide"
        )
        self.assertLess(narrow.upkeep_share, wide.upkeep_share)
        # A real finding about the method, not about the world.
        self.assertGreater(wide.upkeep_share - narrow.upkeep_share, 0.05)


class TestEvalDensity(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = self.tmp / "memory.db"

    def test_groups_by_title_prefix(self):
        make_memory_db(self.db, [
            (1, "reflection", "读某篇文章", "这不是装饰，是事实"),
            (2, "episode", "做了一件事", "这不是装饰，是事实"),
            (3, "reflection", "读另一篇", "普通的内容"),
        ])
        density = measure.eval_density(str(self.db), ("不是装饰",), "t")
        self.assertEqual(density.read_entries, 2)
        self.assertEqual(density.read_hits, 1)
        self.assertEqual(density.work_entries, 1)
        self.assertEqual(density.work_hits, 1)

    def test_marker_set_changes_the_answer(self):
        """This is the failure that motivated the module."""
        make_memory_db(self.db, [
            (1, "reflection", "读甲", "恰恰如此"),
            (2, "reflection", "读乙", "普通内容"),
            (3, "episode", "工作丙", "恰恰如此"),
            (4, "episode", "工作丁", "普通内容"),
        ])
        broad = measure.eval_density(
            str(self.db), measure.BROAD_EVAL_MARKERS, "broad"
        )
        minimal = measure.eval_density(
            str(self.db), measure.MINIMAL_EVAL_MARKERS, "minimal"
        )
        self.assertNotEqual(broad.read_rate, minimal.read_rate)

    def test_excluded_ids_are_skipped(self):
        make_memory_db(self.db, [
            (1, "reflection", "读甲", "不是装饰"),
            (2, "reflection", "读乙", "不是装饰"),
        ])
        with_all = measure.eval_density(str(self.db), ("不是装饰",), "t")
        without = measure.eval_density(
            str(self.db), ("不是装饰",), "t", exclude_ids=(2,)
        )
        self.assertEqual(with_all.read_entries, 2)
        self.assertEqual(without.read_entries, 1)


class TestMemoryComposition(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = self.tmp / "memory.db"

    def test_counts_evidence_markers(self):
        make_memory_db(self.db, [
            (1, "reflection", "有证据",
             "数字 1 2 3 「引用」 因为 所以 但是 因此 而且 意味着 判据"),
        ])
        composition = measure.memory_composition(str(self.db))
        self.assertEqual(composition.entries, 1)
        self.assertEqual(composition.with_numbers, 1)
        self.assertEqual(composition.with_quotes, 1)
        self.assertEqual(composition.with_reasoning, 1)
        self.assertEqual(composition.unsupported, [])

    def test_flags_entry_without_evidence(self):
        make_memory_db(self.db, [
            (1, "reflection", "没有证据", "只是一些话。"),
        ])
        composition = measure.memory_composition(str(self.db))
        self.assertEqual(len(composition.unsupported), 1)
        self.assertEqual(composition.unsupported[0][0], 1)


class TestReport(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.agent = self.tmp / "agent.db"
        self.memory = self.tmp / "memory.db"
        make_agent_db(self.agent, [(100, 1000, "fw context"), (400, 0, "work")])
        make_memory_db(self.memory, [
            (1, "reflection", "读甲", "这不是装饰 1 2 3 「x」 因为 所以"),
            (2, "episode", "工作乙", "1 2 3 「x」 因为 所以"),
        ])

    def test_text_report_states_methods(self):
        text = measure.report_text(str(self.agent), str(self.memory))
        self.assertIn("definition:", text)
        self.assertIn("CAUTION:", text)
        self.assertIn("spread across marker sets", text)

    def test_json_report_carries_markers(self):
        data = json.loads(measure.report_json(str(self.agent), str(self.memory)))
        self.assertIn("definition", data["tokens"])
        self.assertEqual(len(data["upkeep"]), 3)
        for entry in data["upkeep"]:
            self.assertIn("markers", entry)
        self.assertEqual(len(data["evaluative_language"]), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
