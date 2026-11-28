"""Tests for recovering article text from JS-rendered pages."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mote_tools import recover  # noqa: E402


class TestJsonLd(unittest.TestCase):
    def test_article_body(self):
        html = """
        <html><head><script type="application/ld+json">
        {"@context":"https://schema.org","@type":"NewsArticle",
         "headline":"A Headline","datePublished":"2026-11-26",
         "author":{"@type":"Person","name":"An Author"},
         "articleBody":"<p>The body of the article, long enough to matter.</p>"}
        </script></head><body><div id="app"></div></body></html>
        """
        info = recover.extract_jsonld(html)
        self.assertEqual(info["headline"], "A Headline")
        self.assertEqual(info["date"], "2026-11-26")
        self.assertEqual(info["author"], "An Author")
        self.assertIn("body of the article", info["text"])

    def test_graph_array(self):
        html = """
        <script type="application/ld+json">
        {"@graph":[{"@type":"WebSite","name":"Site"},
                   {"@type":"Article","headline":"Graphed","articleBody":"Graph body text here."}]}
        </script>
        """
        info = recover.extract_jsonld(html)
        self.assertEqual(info["headline"], "Graphed")
        self.assertIn("Graph body text", info["text"])

    def test_malformed_json_ignored(self):
        html = '<script type="application/ld+json">{not valid json</script>'
        info = recover.extract_jsonld(html)
        self.assertEqual(info["text"], "")

    def test_no_jsonld(self):
        info = recover.extract_jsonld("<html><body>plain</body></html>")
        self.assertEqual(info["headline"], "")


class TestEmbeddedJson(unittest.TestCase):
    def test_body_html_field(self):
        import json
        payload = json.dumps({
            "body_html": "<p>Embedded body content that should be found.</p>",
            "title": "x",
        })
        html = f"<html><body><script>{payload}</script></body></html>"
        found = recover.extract_embedded_json(html)
        self.assertIn("Embedded body content", found)

    def test_no_embedded_json(self):
        self.assertEqual(recover.extract_embedded_json("<html></html>"), "")


class TestRecover(unittest.TestCase):
    def test_prefers_jsonld(self):
        html = """
        <html><head><script type="application/ld+json">
        {"@type":"Article","headline":"H","articleBody":"<p>JSON-LD body text wins here.</p>"}
        </script></head><body><div></div></body></html>
        """
        _, out = recover.recover(html)
        self.assertIn("JSON-LD body text", out)

    def test_falls_back_to_embedded(self):
        import json
        payload = json.dumps({"body_html": "<p>Embedded fallback body.</p>"})
        html = f"<html><body><script>{payload}</script></body></html>"
        _, out = recover.recover(html)
        self.assertIn("Embedded fallback body", out)

    def test_falls_back_to_meta_description(self):
        html = (
            '<html><head><meta property="og:description" content="'
            + "A fairly long meta description that should be used as a summary. " * 3
            + '"></head><body></body></html>'
        )
        _, out = recover.recover(html)
        self.assertIn("meta description", out)

    def test_nothing_to_recover(self):
        self.assertEqual(recover.recover("<html><body></body></html>"), ("", ""))

    def test_site_boilerplate_is_not_offered_as_content(self):
        """og:description holding the site's 'about' copy is not the article."""
        html = (
            '<html><head>'
            '<meta property="og:title" content="知乎 - 有问题，就会有答案">'
            '<meta property="og:description" content="'
            + "知乎，中文互联网高质量的问答社区和创作者聚集的原创内容平台，"
              "于 2011 年 1 月正式上线，用我们的见解启迪你的智慧，服务广大用户。 "
              * 2
            + '">'
            "</head><body></body></html>"
        )
        _, out = recover.recover(html)
        self.assertEqual(out, "", "site boilerplate must not be returned as content")

    def test_real_description_is_still_returned(self):
        html = (
            '<html><head><meta property="og:description" content="'
            + "A genuine article summary that describes what this page is about "
              "and why it matters to the reader. "
            + '"></head><body></body></html>'
        )
        _, out = recover.recover(html)
        self.assertIn("genuine article summary", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
