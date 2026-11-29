"""Tests for content-shape classification.

The important property is not that shapes are detected, but that they are
*recorded* rather than guessed: an entry without a shape tag stays
unlabelled.
"""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mote_tools import shapes  # noqa: E402


def make_memory_db(path, entries):
    db = sqlite3.connect(str(path))
    db.execute(
        """CREATE TABLE episodes (
               id INTEGER PRIMARY KEY, ts TEXT, kind TEXT, title TEXT,
               detail TEXT, importance INTEGER, tags TEXT, archived INTEGER,
               hash TEXT, summary TEXT, source TEXT, archived_at TEXT)"""
    )
    for entry_id, kind, title, tags in entries:
        db.execute(
            "INSERT INTO episodes (id, ts, kind, title, detail, importance,"
            " tags, archived, summary) VALUES (?, 't', ?, ?, '', 3, ?, 0, '')",
            (entry_id, kind, title, tags),
        )
    db.commit()
    db.close()


class TestShapeFromTags(unittest.TestCase):
    def test_reads_the_tag(self):
        self.assertEqual(
            shapes.shape_from_tags("reflection,shape:method,danluu"), "method"
        )

    def test_case_insensitive(self):
        self.assertEqual(shapes.shape_from_tags("shape:QUESTION"), "question")

    def test_absent_tag(self):
        self.assertIsNone(shapes.shape_from_tags("reflection,danluu"))
        self.assertIsNone(shapes.shape_from_tags(""))

    def test_unknown_shape_is_ignored(self):
        self.assertIsNone(shapes.shape_from_tags("shape:banana"))


class TestClassify(unittest.TestCase):
    def test_recorded_shape_wins(self):
        result = shapes.classify_entry("读 X", "改成", "shape:detail")
        self.assertEqual(result.shape, "detail")
        self.assertTrue(result.is_known)

    def test_unlabelled_is_not_guessed(self):
        """An entry with no tag stays unlabelled, whatever its text says."""
        result = shapes.classify_entry(
            "读 X", "我给自己定一条规则，改成这个做法，因为判据是这样", ""
        )
        self.assertEqual(result.shape, "unlabelled")
        self.assertFalse(result.is_known)
        self.assertEqual(result.confidence, 0.0)


class TestSuggest(unittest.TestCase):
    def test_suggests_but_does_not_classify(self):
        suggestion = shapes.suggest_shape("读 X", "我给自己定一条规则")
        self.assertEqual(suggestion, "method")

    def test_no_hints_gives_none(self):
        self.assertIsNone(shapes.suggest_shape("标题", "正文"))


class TestReport(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = self.tmp / "memory.db"

    def test_groups_by_shape(self):
        make_memory_db(self.db, [
            (1, "reflection", "A", "shape:method"),
            (2, "reflection", "B", "shape:method"),
            (3, "reflection", "C", "shape:detail"),
            (4, "episode", "D", ""),
        ])
        report = shapes.build_report(str(self.db))
        self.assertEqual(report.total, 4)
        self.assertEqual(report.labelled, 3)
        self.assertEqual(report.unlabelled, 1)
        self.assertEqual(report.by_shape["method"].count, 2)
        self.assertEqual(report.by_shape["detail"].count, 1)
        self.assertEqual(report.by_shape["unlabelled"].count, 1)

    def test_source_of_is_recorded(self):
        make_memory_db(self.db, [(1, "reflection", "A", "shape:method")])
        report = shapes.build_report(str(self.db), source_of=lambda _id: "danluu.com")
        self.assertEqual(report.by_shape["method"].sources["danluu.com"], 1)

    def test_ordered_puts_unknown_last(self):
        make_memory_db(self.db, [
            (1, "reflection", "A", ""),
            (2, "reflection", "B", "shape:method"),
        ])
        report = shapes.build_report(str(self.db))
        ordered = report.ordered()
        self.assertEqual(ordered[-1].shape, "unlabelled")

    def test_format_states_the_definition(self):
        make_memory_db(self.db, [(1, "reflection", "A", "shape:method")])
        report = shapes.build_report(str(self.db))
        text = shapes.format_report(report)
        self.assertIn("definition:", text)
        self.assertIn("never guessed", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
