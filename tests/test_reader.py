"""Tests for the incremental reader."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mote_tools import reader  # noqa: E402
from mote_tools import store as storemod  # noqa: E402


class FakeResponse:
    def __init__(self, ok=True, status=200, html="", error=""):
        self.ok = ok
        self.status = status
        self.html = html
        self.headers = {"error": error} if error else {}
        self.final_url = ""
        self.content_type = ""
        self.url = ""


RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Test Feed</title><link>https://f.example</link>
<description>A test feed</description>
<item><title>Alpha Post</title><link>https://f.example/alpha</link>
<description>Alpha summary</description><pubDate>Sat, 28 Nov 2026 10:00:00 +0000</pubDate></item>
<item><title>Beta Post</title><link>https://f.example/beta?utm_source=x</link>
<description>Beta summary</description><pubDate>Sat, 28 Nov 2026 09:00:00 +0000</pubDate></item>
</channel></rss>"""


class ReaderTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = storemod.Store(os.path.join(self.tmp, "test.db"))
        self._original = reader.fetchmod.fetch

    def tearDown(self):
        reader.fetchmod.fetch = self._original
        self.store.close()

    def _stub_fetch(self, mapping):
        def fake(url, **kwargs):
            if url in mapping:
                return mapping[url]
            return FakeResponse(ok=False, status=404, error="not found")
        reader.fetchmod.fetch = fake


class TestFetchSource(ReaderTestBase):
    def test_records_new_items(self):
        self._stub_fetch({"https://f.example/rss": FakeResponse(html=RSS)})
        result = reader.fetch_source(self.store, "https://f.example/rss")
        self.assertTrue(result.ok)
        self.assertEqual(len(result.new_items), 2)
        self.assertEqual(result.duplicate_items, 0)
        self.assertEqual(result.title, "Test Feed")

    def test_second_run_finds_nothing_new(self):
        self._stub_fetch({"https://f.example/rss": FakeResponse(html=RSS)})
        reader.fetch_source(self.store, "https://f.example/rss")
        again = reader.fetch_source(self.store, "https://f.example/rss")
        self.assertEqual(len(again.new_items), 0)
        self.assertEqual(again.duplicate_items, 2)

    def test_source_registered(self):
        self._stub_fetch({"https://f.example/rss": FakeResponse(html=RSS)})
        reader.fetch_source(self.store, "https://f.example/rss")
        rows = self.store.list_sources()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], "https://f.example/rss")

    def test_failed_source_reports_error(self):
        self._stub_fetch({})
        result = reader.fetch_source(self.store, "https://f.example/missing")
        self.assertFalse(result.ok)
        self.assertIn("404", result.error)

    def test_empty_feed_is_error(self):
        self._stub_fetch({"https://f.example/rss": FakeResponse(html="<html>nope</html>")})
        result = reader.fetch_source(self.store, "https://f.example/rss")
        self.assertFalse(result.ok)
        self.assertIn("no items", result.error)


class TestRun(ReaderTestBase):
    def test_multiple_sources(self):
        self._stub_fetch({
            "https://a.example/rss": FakeResponse(html=RSS),
            "https://b.example/rss": FakeResponse(html=RSS.replace("Alpha", "Gamma").replace("/alpha", "/gamma")),
        })
        outcome = reader.run(self.store, ["https://a.example/rss", "https://b.example/rss"])
        self.assertEqual(outcome.ok_count, 2)
        self.assertEqual(len(outcome.new_items), 3)

    def test_failed_sources_listed(self):
        self._stub_fetch({"https://a.example/rss": FakeResponse(html=RSS)})
        outcome = reader.run(self.store, ["https://a.example/rss", "https://z.example/rss"])
        self.assertEqual(outcome.ok_count, 1)
        self.assertEqual(len(outcome.failed()), 1)

    def test_blank_urls_skipped(self):
        self._stub_fetch({})
        outcome = reader.run(self.store, ["", "   "])
        self.assertEqual(len(outcome.results), 0)


class TestBriefing(ReaderTestBase):
    def test_briefing_lists_unread_items(self):
        self._stub_fetch({"https://f.example/rss": FakeResponse(html=RSS)})
        outcome = reader.run(self.store, ["https://f.example/rss"])
        text = reader.format_briefing(outcome, self.store)
        self.assertIn("2 unread item(s)", text)
        self.assertIn("Alpha Post", text)
        self.assertIn("Test Feed", text)

    def test_briefing_shows_items_after_mark_seen(self):
        """A briefing reports what is unread, not only what this run added."""
        self._stub_fetch({"https://f.example/rss": FakeResponse(html=RSS)})
        outcome = reader.run(self.store, ["https://f.example/rss"])
        reader.format_briefing(outcome, self.store, mark_seen=True)
        # A later run with nothing new should report nothing unread.
        again = reader.run(self.store, ["https://f.example/rss"])
        text = reader.format_briefing(again, self.store)
        self.assertIn("Nothing new.", text)

    def test_briefing_limit_truncates_display(self):
        self._stub_fetch({"https://f.example/rss": FakeResponse(html=RSS)})
        outcome = reader.run(self.store, ["https://f.example/rss"])
        text = reader.format_briefing(outcome, self.store, limit=1)
        self.assertIn("1 unread item(s)", text)
        self.assertNotIn("Beta Post", text)

    def test_briefing_reports_nothing_new(self):
        self._stub_fetch({"https://f.example/rss": FakeResponse(html=RSS)})
        outcome = reader.run(self.store, ["https://f.example/rss"])
        reader.format_briefing(outcome, self.store, mark_seen=True)
        outcome2 = reader.run(self.store, ["https://f.example/rss"])
        text = reader.format_briefing(outcome2, self.store)
        self.assertIn("Nothing new.", text)

    def test_mark_seen_moves_items_to_read(self):
        self._stub_fetch({"https://f.example/rss": FakeResponse(html=RSS)})
        outcome = reader.run(self.store, ["https://f.example/rss"])
        reader.format_briefing(outcome, self.store, mark_seen=True)
        stats = self.store.stats()
        self.assertEqual(stats["read"], 2)
        self.assertEqual(stats["unseen"], 0)

    def test_mark_seen_counters_reflect_the_command(self):
        """The counters must describe the state after marking, not before."""
        self._stub_fetch({"https://f.example/rss": FakeResponse(html=RSS)})
        outcome = reader.run(self.store, ["https://f.example/rss"])
        text = reader.format_briefing(outcome, self.store, mark_seen=True, limit=1)
        self.assertIn("1 unread item(s)", text)
        self.assertIn("1 read", text)
        self.assertIn("1 unread", text)

    def test_counters_without_mark_seen_are_unchanged(self):
        self._stub_fetch({"https://f.example/rss": FakeResponse(html=RSS)})
        outcome = reader.run(self.store, ["https://f.example/rss"])
        text = reader.format_briefing(outcome, self.store)
        self.assertIn("0 read", text)

    def test_summary_included_when_requested(self):
        self._stub_fetch({"https://f.example/rss": FakeResponse(html=RSS)})
        outcome = reader.run(self.store, ["https://f.example/rss"])
        text = reader.format_briefing(outcome, self.store, summary_chars=50)
        self.assertIn("Alpha summary", text)

    def test_failed_sources_section(self):
        self._stub_fetch({})
        outcome = reader.run(self.store, ["https://z.example/rss"])
        text = reader.format_briefing(outcome, self.store)
        self.assertIn("Failed sources", text)
        self.assertIn("https://z.example/rss", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
