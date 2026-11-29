"""Tests for reasoning records: keeping the path, not just the result."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mote_tools import reasoning  # noqa: E402


class TestRecord(unittest.TestCase):
    def test_round_trips_through_dict(self):
        record = reasoning.ReasoningRecord(
            question="Q?",
            method="M",
            result="R",
            path=["step one", "step two"],
            confidence="high",
            tags=["a"],
        )
        data = record.to_dict()
        self.assertEqual(data["question"], "Q?")
        self.assertEqual(data["path"], ["step one", "step two"])
        self.assertIn("created", data)

    def test_markdown_includes_the_path(self):
        record = reasoning.ReasoningRecord(
            question="Q?", method="M", result="R",
            path=["the dead end that was abandoned"],
        )
        text = record.to_markdown()
        self.assertIn("**method:**", text)
        self.assertIn("**result:**", text)
        self.assertIn("the dead end that was abandoned", text)

    def test_confidence_is_always_shown(self):
        record = reasoning.ReasoningRecord(
            question="Q?", method="M", result="R", confidence="low"
        )
        self.assertIn("**confidence:** low", record.to_markdown())


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_save_and_load(self):
        reasoning.save(
            reasoning.ReasoningRecord(question="Q1", method="M", result="R"),
            self.tmp,
        )
        reasoning.save(
            reasoning.ReasoningRecord(question="Q2", method="M", result="R"),
            self.tmp,
        )
        records = reasoning.load(self.tmp)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].question, "Q1")

    def test_path_survives_the_round_trip(self):
        reasoning.save(
            reasoning.ReasoningRecord(
                question="Q", method="M", result="R",
                path=["first attempt was wrong", "second attempt worked"],
            ),
            self.tmp,
        )
        records = reasoning.load(self.tmp)
        self.assertEqual(
            records[0].path,
            ["first attempt was wrong", "second attempt worked"],
        )

    def test_find_matches_question_or_result(self):
        reasoning.save(
            reasoning.ReasoningRecord(question="token accounting", method="M", result="R"),
            self.tmp,
        )
        reasoning.save(
            reasoning.ReasoningRecord(question="other", method="M", result="mentions tokens"),
            self.tmp,
        )
        self.assertEqual(len(reasoning.find("token", self.tmp)), 2)
        self.assertEqual(len(reasoning.find("other", self.tmp)), 1)

    def test_load_missing_directory_is_empty(self):
        self.assertEqual(reasoning.load(self.tmp / "nope"), [])

    def test_malformed_line_is_skipped(self):
        reasoning.save(
            reasoning.ReasoningRecord(question="Q", method="M", result="R"),
            self.tmp,
        )
        path = self.tmp / "reasoning.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write("{not json\n")
        records = reasoning.load(self.tmp)
        self.assertEqual(len(records), 1)


class TestDeadEndExtraction(unittest.TestCase):
    def test_finds_error_lines(self):
        text = """
some normal output
Traceback (most recent call last):
error: could not fetch
another normal line
"""
        found = reasoning.extract_dead_ends(text)
        self.assertTrue(any("Traceback" in f for f in found))

    def test_finds_empty_results(self):
        text = "0 items found\n5 entries\n"
        found = reasoning.extract_dead_ends(text)
        self.assertTrue(any("0 items" in f for f in found))

    def test_normal_output_is_not_a_dead_end(self):
        text = "all page types extracted content\n42 records\n"
        self.assertEqual(reasoning.extract_dead_ends(text), [])

    def test_limit_is_respected(self):
        text = "\n".join(f"error: thing {i}" for i in range(50))
        self.assertLessEqual(len(reasoning.extract_dead_ends(text, limit=5)), 5)


class TestRender(unittest.TestCase):
    def test_render_empty(self):
        self.assertIn("No reasoning records", reasoning.render([]))

    def test_render_newest_first(self):
        tmp = Path(tempfile.mkdtemp())
        reasoning.save(reasoning.ReasoningRecord(question="older", method="M", result="R"), tmp)
        reasoning.save(reasoning.ReasoningRecord(question="newer", method="M", result="R"), tmp)
        text = reasoning.render(reasoning.load(tmp))
        self.assertLess(text.index("newer"), text.index("older"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
