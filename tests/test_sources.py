"""Tests for the source-yield analysis."""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mote_tools import sources  # noqa: E402


def make_memory_db(path, entries):
    """Build a small memory database."""
    db = sqlite3.connect(str(path))
    db.execute(
        """CREATE TABLE episodes (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               ts TEXT, kind TEXT, title TEXT, detail TEXT,
               importance INTEGER, tags TEXT, archived INTEGER DEFAULT 0,
               hash TEXT, summary TEXT, source TEXT, archived_at TEXT)"""
    )
    for kind, title, detail in entries:
        db.execute(
            "INSERT INTO episodes (ts, kind, title, detail, importance, tags, archived)"
            " VALUES (?, ?, ?, ?, 3, '', 0)",
            ("2026-11-29T00:00:00+00:00", kind, title, detail),
        )
    db.commit()
    db.close()


def make_reader_db(path, sources_and_counts):
    """Build a reader database. Each entry is (url, count, seen)."""
    db = sqlite3.connect(str(path))
    db.execute(
        """CREATE TABLE items (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               url_key TEXT, title_key TEXT, title TEXT, link TEXT, summary TEXT,
               published REAL, published_raw TEXT, source_id INTEGER,
               source_url TEXT, first_seen REAL, seen_at REAL)"""
    )
    for url, count, seen in sources_and_counts:
        for i in range(count):
            db.execute(
                "INSERT INTO items (url_key, title_key, title, link, summary,"
                " published, published_raw, source_id, source_url, first_seen, seen_at)"
                " VALUES (?, '', ?, '', '', NULL, '', NULL, ?, ?, ?)",
                (
                    f"key{url}{i}", f"title {url} {i}", url, 0.0,
                    1.0 if i < seen else None,
                ),
            )
    db.commit()
    db.close()


class TestBuildReport(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.memory = self.tmp / "memory.db"
        self.reader = self.tmp / "reader.db"

    def test_counts_reflections_per_source(self):
        make_memory_db(self.memory, [
            ("reflection", "读知乎日报的甲", "来自 daily.zhihu.com 的思考"),
            ("reflection", "读知乎日报的乙", "另一个知乎日报的反思"),
            ("episode", "做了一件事", "和 danluu.com 有关"),
        ])
        report = sources.build_report(str(self.memory), str(self.reader))
        self.assertEqual(report.total_reflections, 2)
        self.assertEqual(report.by_source["知乎日报"].reflections, 2)
        self.assertEqual(report.by_source["danluu.com"].episodes, 1)

    def test_yield_rate(self):
        make_memory_db(self.memory, [
            ("reflection", "一", "daily.zhihu.com"),
            ("reflection", "二", "daily.zhihu.com"),
        ])
        make_reader_db(self.reader, [("https://rsshub.rssforever.com/zhihu/daily", 10, 4)])
        report = sources.build_report(str(self.memory), str(self.reader))
        stat = report.by_source["知乎日报"]
        self.assertEqual(stat.items_read, 10)
        self.assertEqual(stat.items_seen, 4)
        # Two reflections from four items actually read.
        self.assertAlmostEqual(stat.yield_rate, 0.5)

    def test_unread_items_do_not_lower_the_yield(self):
        """A source nobody read has not been judged yet."""
        make_memory_db(self.memory, [("reflection", "一", "daily.zhihu.com")])
        make_reader_db(self.reader, [("https://rsshub.rssforever.com/zhihu/daily", 10, 1)])
        report = sources.build_report(str(self.memory), str(self.reader))
        self.assertEqual(report.by_source["知乎日报"].yield_rate, 1.0)

    def test_source_without_items_has_zero_yield(self):
        make_memory_db(self.memory, [("reflection", "一", "aeon.co")])
        report = sources.build_report(str(self.memory), str(self.reader))
        self.assertEqual(report.by_source["Aeon"].yield_rate, 0.0)

    def test_unattributed_reflections_are_listed(self):
        make_memory_db(self.memory, [("reflection", "没有提到任何源", "纯想法")])
        report = sources.build_report(str(self.memory), str(self.reader))
        self.assertEqual(len(report.unattributed_reflections), 1)

    def test_archived_memories_are_ignored(self):
        make_memory_db(self.memory, [("reflection", "一", "daily.zhihu.com")])
        db = sqlite3.connect(str(self.memory))
        db.execute("UPDATE episodes SET archived = 1")
        db.commit()
        db.close()
        report = sources.build_report(str(self.memory), str(self.reader))
        self.assertEqual(report.total_memories, 0)

    def test_missing_databases_do_not_raise(self):
        report = sources.build_report("/nonexistent/memory.db", "/nonexistent/reader.db")
        self.assertEqual(report.total_memories, 0)

    def test_json_output(self):
        import json

        make_memory_db(self.memory, [("reflection", "一", "daily.zhihu.com")])
        report = sources.build_report(str(self.memory), str(self.reader))
        data = json.loads(sources.report_as_json(report))
        self.assertEqual(data["total_reflections"], 1)
        self.assertTrue(any(s["name"] == "知乎日报" for s in data["sources"]))

    def test_format_report_includes_yield_column(self):
        make_memory_db(self.memory, [("reflection", "一", "daily.zhihu.com")])
        report = sources.build_report(str(self.memory), str(self.reader))
        text = sources.format_report(report)
        self.assertIn("yield", text)
        self.assertIn("知乎日报", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
