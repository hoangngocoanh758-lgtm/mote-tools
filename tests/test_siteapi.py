"""Tests for site-specific API fallback recovery."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mote_tools import siteapi  # noqa: E402


class FakeResponse:
    def __init__(self, html="", ok=True, status=200):
        self.html = html
        self.ok = ok
        self.status = status


def fake_fetch(pages):
    """A fetch that answers from a dict of url -> response."""
    def fetch(url, timeout=20, **kwargs):
        return pages.get(url, FakeResponse(ok=False, status=404))
    return fetch


class TestApiUrlDiscovery(unittest.TestCase):
    def test_path_written_in_html(self):
        html = '<script>fetch("/api/4/news/12345")</script>'
        urls = siteapi._find_api_urls(html, "https://example.com/story/12345")
        self.assertIn("/api/4/news/12345", urls)

    def test_derived_from_article_id(self):
        html = "<html><body>" + "x" * 3000 + "</body></html>"
        urls = siteapi._find_api_urls(html, "https://example.com/story/12345")
        self.assertIn("/api/4/news/12345", urls)
        self.assertIn("/api/v4/articles/12345", urls)

    def test_no_id_in_url(self):
        html = "<html></html>"
        urls = siteapi._find_api_urls(html, "https://example.com/about")
        self.assertEqual(urls, [])

    def test_absolute_url(self):
        self.assertEqual(
            siteapi._absolute("/api/x", "https://example.com/p/1"),
            "https://example.com/api/x",
        )
        self.assertEqual(
            siteapi._absolute("https://other.com/api/x", "https://example.com/p/1"),
            "https://other.com/api/x",
        )


class TestJsonExtraction(unittest.TestCase):
    def test_html_field_found(self):
        payload = {"body": "<p>Real article body content that is long enough.</p>"}
        self.assertIn("Real article body", siteapi._html_from_json(payload))

    def test_nested_html_field_found(self):
        payload = {
            "data": {"story": {"content": "<p>Nested body content, long enough to count.</p>"}}
        }
        self.assertIn("Nested body", siteapi._html_from_json(payload))

    def test_short_fragment_ignored(self):
        payload = {"body": "<p>x</p>"}
        self.assertEqual(siteapi._html_from_json(payload), "")

    def test_plain_text_not_treated_as_html(self):
        payload = {"title": "Just a title"}
        self.assertEqual(siteapi._html_from_json(payload), "")

    def test_title_found(self):
        payload = {"title": "The Headline", "body": "<p>Body content here.</p>"}
        self.assertEqual(siteapi._title_from_json(payload), "The Headline")


class TestTryApiEndpoint(unittest.TestCase):
    def test_finds_body_via_api(self):
        import json

        api = json.dumps({
            "title": "汉字简化的过程中",
            "body": "<p>" + "这是一篇真正的文章内容。" * 10 + "</p>",
        }, ensure_ascii=False)
        pages = {
            "https://daily.zhihu.com/api/4/news/999": FakeResponse(html=api),
        }
        title, body = siteapi.try_api_endpoint(
            "<html>" + "x" * 3000 + "</html>",
            "https://daily.zhihu.com/story/999",
            fake_fetch(pages),
        )
        self.assertEqual(title, "汉字简化的过程中")
        self.assertIn("这是一篇真正的文章内容", body)

    def test_no_api_available(self):
        title, body = siteapi.try_api_endpoint(
            "<html>" + "x" * 3000 + "</html>",
            "https://example.com/story/999",
            fake_fetch({}),
        )
        self.assertEqual((title, body), ("", ""))

    def test_short_page_is_skipped(self):
        """A tiny page is not worth probing with API guesses."""
        calls = []

        def fetch(url, timeout=20, **kwargs):
            calls.append(url)
            return FakeResponse(ok=False, status=404)

        siteapi.try_api_endpoint("<html>tiny</html>", "https://e.com/s/1", fetch)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
