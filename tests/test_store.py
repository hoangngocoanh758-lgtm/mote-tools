"""Tests for the persistent item store."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mote_tools import store as storemod  # noqa: E402


class TestNormalization(unittest.TestCase):
    def test_tracking_params_removed(self):
        a = storemod.normalize_url("https://example.com/post?utm_source=x&id=7")
        b = storemod.normalize_url("https://example.com/post?id=7")
        self.assertEqual(a, b)

    def test_www_and_case_ignored(self):
        a = storemod.normalize_url("https://WWW.Example.COM/Post")
        b = storemod.normalize_url("https://example.com/Post")
        self.assertEqual(a, b)

    def test_trailing_slash_ignored(self):
        a = storemod.normalize_url("https://example.com/post/")
        b = storemod.normalize_url("https://example.com/post")
        self.assertEqual(a, b)

    def test_fragment_ignored(self):
        a = storemod.normalize_url("https://example.com/post#section")
        b = storemod.normalize_url("https://example.com/post")
        self.assertEqual(a, b)

    def test_query_order_ignored(self):
        a = storemod.normalize_url("https://example.com/p?a=1&b=2")
        b = storemod.normalize_url("https://example.com/p?b=2&a=1")
        self.assertEqual(a, b)

    def test_meaningful_params_kept(self):
        a = storemod.normalize_url("https://example.com/p?id=7")
        b = storemod.normalize_url("https://example.com/p")
        self.assertNotEqual(a, b)

    def test_title_suffix_stripped(self):
        a = storemod.normalize_title("Some Great Post - The Publisher")
        b = storemod.normalize_title("Some Great Post")
        self.assertEqual(a, b)

    def test_title_case_and_punctuation_ignored(self):
        a = storemod.normalize_title("Hello, World!")
        b = storemod.normalize_title("hello world")
        self.assertEqual(a, b)

    def test_short_suffix_not_stripped(self):
        # A long hyphenated title is not a publisher suffix.
        title = "A Study of Something - and then a very long continuation here"
        self.assertIn("continuation", storemod.normalize_title(title))


class TestDates(unittest.TestCase):
    def test_rfc822(self):
        value = storemod.parse_date("Sat, 28 Nov 2026 15:55:42 +0000")
        self.assertIsNotNone(value)

    def test_iso_with_z(self):
        value = storemod.parse_date("2026-11-27T23:57:17Z")
        self.assertIsNotNone(value)

    def test_iso_with_offset(self):
        value = storemod.parse_date("2026-11-27T23:57:17+08:00")
        self.assertIsNotNone(value)

    def test_garbage(self):
        self.assertIsNone(storemod.parse_date("not a date"))


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = storemod.Store(os.path.join(self.tmp, "test.db"))

    def tearDown(self):
        self.store.close()

    def test_add_and_unseen(self):
        is_new, item = self.store.add_item("First Post", "https://example.com/1")
        self.assertTrue(is_new)
        self.assertEqual(item.title, "First Post")
        unseen = self.store.unseen()
        self.assertEqual(len(unseen), 1)

    def test_duplicate_url_rejected(self):
        self.store.add_item("First Post", "https://example.com/1")
        is_new, _ = self.store.add_item("First Post", "https://example.com/1")
        self.assertFalse(is_new)
        self.assertEqual(self.store.stats()["total"], 1)

    def test_tracking_variant_is_duplicate(self):
        self.store.add_item("First Post", "https://example.com/1")
        is_new, _ = self.store.add_item(
            "First Post", "https://www.example.com/1?utm_source=twitter"
        )
        self.assertFalse(is_new)
        self.assertEqual(self.store.stats()["total"], 1)

    def test_same_title_different_url_is_duplicate(self):
        self.store.add_item("Shared Title", "https://a.example.com/1")
        is_new, _ = self.store.add_item("Shared Title", "https://b.example.com/2")
        self.assertFalse(is_new)
        self.assertEqual(self.store.stats()["total"], 1)

    def test_title_suffix_variant_is_duplicate(self):
        self.store.add_item("Shared Title", "https://a.example.com/1")
        is_new, _ = self.store.add_item(
            "Shared Title - Some Publisher", "https://b.example.com/2"
        )
        self.assertFalse(is_new)

    def test_different_titles_different_items(self):
        self.store.add_item("Post One", "https://example.com/1")
        is_new, _ = self.store.add_item("Post Two", "https://example.com/2")
        self.assertTrue(is_new)
        self.assertEqual(self.store.stats()["total"], 2)

    def test_mark_seen(self):
        self.store.add_item("Post One", "https://example.com/1")
        items = self.store.unseen()
        self.assertEqual(len(items), 1)
        count = self.store.mark_seen([items[0].id])
        self.assertEqual(count, 1)
        self.assertEqual(len(self.store.unseen()), 0)
        self.assertEqual(self.store.stats()["seen"], 1)

    def test_mark_seen_twice_is_safe(self):
        self.store.add_item("Post One", "https://example.com/1")
        item = self.store.unseen()[0]
        self.store.mark_seen([item.id])
        self.assertEqual(self.store.mark_seen([item.id]), 0)

    def test_sources(self):
        sid = self.store.add_source("https://example.com/feed", "Example Feed")
        self.assertGreater(sid, 0)
        again = self.store.add_source("https://example.com/feed", "Example Feed")
        self.assertEqual(sid, again)
        self.assertEqual(len(self.store.list_sources()), 1)

    def test_remove_source_removes_its_items(self):
        sid = self.store.add_source("https://example.com/feed")
        self.store.add_item(
            "Post One", "https://example.com/1", source_id=sid,
            source_url="https://example.com/feed",
        )
        self.assertTrue(self.store.remove_source("https://example.com/feed"))
        self.assertEqual(self.store.stats()["total"], 0)

    def test_unseen_filtered_by_source(self):
        self.store.add_item("A", "https://example.com/1", source_url="https://f1")
        self.store.add_item("B", "https://example.com/2", source_url="https://f2")
        self.assertEqual(len(self.store.unseen(source_url="https://f1")), 1)

    def test_persists_across_instances(self):
        self.store.add_item("Post One", "https://example.com/1")
        self.store.close()
        reopened = storemod.Store(self.store.path)
        try:
            self.assertEqual(reopened.stats()["total"], 1)
        finally:
            reopened.close()

    def test_ordering_newest_first(self):
        self.store.add_item(
            "Older", "https://example.com/1", published_raw="Sat, 01 Nov 2026 10:00:00 +0000"
        )
        self.store.add_item(
            "Newer", "https://example.com/2", published_raw="Sat, 28 Nov 2026 10:00:00 +0000"
        )
        titles = [i.title for i in self.store.unseen()]
        self.assertEqual(titles, ["Newer", "Older"])

    def test_known_item_summary_is_refreshed(self):
        """Stored data must not freeze just because it was seen first."""
        self.store.add_item("Post", "https://example.com/1", summary="")
        self.store.add_item("Post", "https://example.com/1", summary="A real summary")
        items = self.store.history()
        self.assertEqual(items[0].summary, "A real summary")
        self.assertEqual(self.store.stats()["total"], 1)

    def test_known_item_date_is_refreshed(self):
        self.store.add_item("Post", "https://example.com/1")
        self.store.add_item(
            "Post", "https://example.com/1", published_raw="Sat, 28 Nov 2026 10:00:00 +0000"
        )
        items = self.store.history()
        self.assertIsNotNone(items[0].published)

    def test_refresh_does_not_duplicate_or_downgrade(self):
        self.store.add_item("Post", "https://example.com/1", summary="Good summary")
        self.store.add_item("Post", "https://example.com/1", summary="")
        items = self.store.history()
        self.assertEqual(items[0].summary, "Good summary")
        self.assertEqual(self.store.stats()["total"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
