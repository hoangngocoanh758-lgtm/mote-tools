"""Tests for saving what was read: archive, drafts, and import."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mote_tools import notes  # noqa: E402


class TestSlugify(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(notes.slugify("Hello World"), "Hello-World")

    def test_punctuation_removed(self):
        self.assertEqual(notes.slugify("Hello, World!"), "Hello-World")

    def test_cjk_kept(self):
        result = notes.slugify("微尘的第一天")
        self.assertIn("微尘", result)

    def test_empty(self):
        self.assertEqual(notes.slugify(""), "untitled")

    def test_only_punctuation(self):
        self.assertEqual(notes.slugify("!!! ???"), "untitled")

    def test_length_capped(self):
        self.assertLessEqual(len(notes.slugify("x" * 200)), 60)


class TestArchive(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_writes_markdown_with_frontmatter(self):
        saved = notes.archive(
            "A Title", "https://example.com/a", "Body text here.",
            directory=self.tmp,
        )
        self.assertTrue(saved.path.exists())
        content = saved.path.read_text(encoding="utf-8")
        self.assertTrue(content.startswith("---"))
        self.assertIn('title: "A Title"', content)
        self.assertIn('url: "https://example.com/a"', content)
        self.assertIn("Body text here.", content)

    def test_source_and_published_recorded(self):
        saved = notes.archive(
            "T", "https://e.com", "body", source="A Feed", published="2026-01-01",
            directory=self.tmp,
        )
        content = saved.path.read_text(encoding="utf-8")
        self.assertIn('source: "A Feed"', content)
        self.assertIn('published: "2026-01-01"', content)

    def test_quotes_in_title_are_escaped(self):
        saved = notes.archive(
            'He said "hello"', "https://e.com", "body", directory=self.tmp
        )
        content = saved.path.read_text(encoding="utf-8")
        fields = notes.read_draft(saved.path)
        self.assertEqual(fields["title"], 'He said "hello"')

    def test_chars_recorded(self):
        saved = notes.archive("T", "https://e.com", "12345", directory=self.tmp)
        self.assertEqual(saved.chars, 5)


class TestDrafts(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_draft_has_blank_thought_by_default(self):
        draft = notes.draft_memory(
            "Title", "https://e.com", "body text", directory=self.tmp
        )
        fields = notes.read_draft(draft.path)
        self.assertIn("write what mattered", fields["thought"])
        self.assertEqual(fields["url"], "https://e.com")
        self.assertEqual(fields["kind"], "knowledge")

    def test_draft_keeps_source_text(self):
        draft = notes.draft_memory(
            "Title", "https://e.com", "the original article body",
            directory=self.tmp,
        )
        content = draft.path.read_text(encoding="utf-8")
        self.assertIn("## source", content)
        self.assertIn("the original article body", content)

    def test_written_thought_is_read_back(self):
        draft = notes.draft_memory(
            "Title", "https://e.com", "body", thought="This mattered to me.",
            directory=self.tmp,
        )
        fields = notes.read_draft(draft.path)
        self.assertEqual(fields["thought"], "This mattered to me.")

    def test_metadata_round_trips(self):
        draft = notes.draft_memory(
            "Title", "https://e.com", "body", kind="reflection",
            importance=5, tags=["a", "b"], directory=self.tmp,
        )
        fields = notes.read_draft(draft.path)
        self.assertEqual(fields["kind"], "reflection")
        self.assertEqual(fields["importance"], "5")
        self.assertEqual(fields["tags"], "a,b")

    def test_list_drafts(self):
        notes.draft_memory("One", "https://e.com/1", "b", directory=self.tmp)
        notes.draft_memory("Two", "https://e.com/2", "b", directory=self.tmp)
        self.assertEqual(len(notes.list_drafts(self.tmp)), 2)

    def test_list_drafts_empty_dir(self):
        empty = self.tmp / "nothing"
        self.assertEqual(notes.list_drafts(empty), [])

    def test_json_output(self):
        import json

        notes.draft_memory("One", "https://e.com/1", "b", directory=self.tmp)
        data = json.loads(notes.drafts_as_json(self.tmp))
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["title"], "One")


class TestImportGuard(unittest.TestCase):
    """A draft with no thought must not become a memory entry."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_placeholder_thought_is_rejected(self):
        draft = notes.draft_memory(
            "Title", "https://e.com", "body", directory=self.tmp
        )
        fields = notes.read_draft(draft.path)
        thought = fields["thought"].strip()
        self.assertTrue(
            not thought or thought.startswith("(write"),
            "an unwritten draft must be detectable as unwritten",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
