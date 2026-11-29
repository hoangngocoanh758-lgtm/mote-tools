"""Tests for the HTML text extractor.

Run with:  PYTHONPATH=src python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mote_tools import fetch as fetchmod  # noqa: E402
from mote_tools import htmltext  # noqa: E402
from mote_tools import store as storemod  # noqa: E402


class TestParsing(unittest.TestCase):
    def test_basic_tree(self):
        root = htmltext.parse("<html><body><p>hi</p></body></html>")
        self.assertEqual(len(root.children), 1)
        self.assertEqual(root.children[0].tag, "html")

    def test_unbalanced_markup_does_not_raise(self):
        for bad in [
            "<p>one<p>two",
            "<div><span>text",
            "</p></div>",
            "<table><tr><td>x",
            "<a href='x'>link",
            "<<>><p>x",
        ]:
            with self.subTest(bad=bad):
                root = htmltext.parse(bad)
                self.assertIsInstance(root.text_content(), str)

    def test_script_and_style_dropped(self):
        doc = htmltext.extract(
            "<html><body><script>var x=1;</script><style>p{}</style>"
            "<p>Real content here.</p></body></html>"
        )
        self.assertNotIn("var x", doc.text())
        self.assertNotIn("p{}", doc.text())
        self.assertIn("Real content", doc.text())

    def test_void_element_before_content_does_not_eat_the_page(self):
        """An <input> has no closing tag: treating it as a container
        discarded everything after it, leaving an empty page."""
        doc = htmltext.extract(
            "<html><body>"
            "<div class='nav'><input type='search' name='q'><button>go</button></div>"
            "<div class='post_content'><p>The actual article body, after a search box.</p></div>"
            "</body></html>"
        )
        self.assertIn("actual article body", doc.text())

    def test_img_before_content_does_not_eat_the_page(self):
        doc = htmltext.extract(
            "<html><body><img src='/logo.png'>"
            "<p>The article body follows an image.</p></body></html>"
        )
        self.assertIn("article body follows", doc.text())

    def test_document_order_is_preserved(self):
        """Text must not drift to the end of a sentence."""
        html = (
            '<p>See <a href="https://example.com">the site</a> for details.</p>'
        )
        doc = htmltext.extract(f"<html><body>{html}</body></html>")
        self.assertIn("the site for details", doc.text())


class TestExtraction(unittest.TestCase):
    def test_title_from_title_tag(self):
        doc = htmltext.extract("<html><head><title>My Page</title></head><body><p>x</p></body></html>")
        self.assertEqual(doc.title, "My Page")

    def test_title_prefers_h1_over_title_when_title_missing(self):
        doc = htmltext.extract("<html><body><h1>Heading</h1><p>Text</p></body></html>")
        self.assertEqual(doc.title, "Heading")

    def test_leading_duplicate_title_removed(self):
        doc = htmltext.extract(
            "<html><head><title>Page</title></head>"
            "<body><h1>Page</h1><p>Body text that is long enough to count.</p></body></html>"
        )
        self.assertEqual(doc.text().count("Page"), 0)
        self.assertIn("Body text", doc.text())

    def test_navigation_removed(self):
        doc = htmltext.extract(
            "<html><body><nav><a href='/a'>Home</a><a href='/b'>About</a></nav>"
            "<p>Substantial article paragraph with actual words in it.</p></body></html>"
        )
        self.assertNotIn("Home", doc.text())

    def test_link_heavy_block_not_chosen(self):
        doc = htmltext.extract(
            "<html><body>"
            "<div class='sidebar'><a href='/1'>One</a><a href='/2'>Two</a>"
            "<a href='/3'>Three</a><a href='/4'>Four</a></div>"
            "<div class='article-content'><p>This is the real article text, and it "
            "has enough words to be worth extracting properly.</p></div>"
            "</body></html>"
        )
        self.assertIn("real article text", doc.text())
        self.assertNotIn("Three", doc.text())

    def test_class_hint_favors_article(self):
        doc = htmltext.extract(
            "<html><body>"
            "<div class='comments'><p>Some comment text that is reasonably long here.</p></div>"
            "<div class='post-content'><p>Actual article body text, long enough to score.</p></div>"
            "</body></html>"
        )
        self.assertIn("Actual article body", doc.text())
        self.assertNotIn("Some comment text", doc.text())

    def test_empty_document(self):
        doc = htmltext.extract("<html><body></body></html>")
        self.assertIsInstance(doc.text(), str)
        self.assertIsInstance(doc.markdown(), str)

    def test_head_and_title_not_in_body_text(self):
        doc = htmltext.extract(
            "<html><head><title>Doc</title></head>"
            "<body><p>Actual body content here.</p></body></html>"
        )
        self.assertNotIn("Doc", doc.text())

    def test_bare_text_is_not_lost(self):
        """Text nodes outside <p> must still reach the output."""
        doc = htmltext.extract(
            "<html><body><div>Loose text without a paragraph wrapper.</div></body></html>"
        )
        self.assertIn("Loose text", doc.text())
        self.assertIn("Loose text", doc.markdown())

    def test_noise_wrapper_with_prose_is_unwrapped_not_deleted(self):
        """HN puts comment text inside div.comment; the text must survive."""
        doc = htmltext.extract(
            "<html><body><table><tr><td>"
            "<span class='comhead'>someuser on July 15</span>"
            "<div class='commtext c00'>The actual comment body text.</div>"
            "</td></tr></table></body></html>"
        )
        self.assertIn("actual comment body", doc.text())

    def test_sidebar_removed_but_article_kept(self):
        doc = htmltext.extract(
            "<html><body>"
            "<div class='sidebar'><p>Sidebar blurb that is fairly long indeed.</p></div>"
            "<div class='article-body'><p>Real article content that matters a lot.</p></div>"
            "</body></html>"
        )
        self.assertIn("Real article content", doc.text())
        self.assertNotIn("Sidebar blurb", doc.text())

    def test_hyphenated_furniture_class_is_removed(self):
        """'mw-editsection' must match even though splitting on '-' loses it."""
        doc = htmltext.extract(
            "<html><body><div class='mw-heading'>"
            "<h2>Section</h2>"
            "<span class='mw-editsection'><span>[</span>"
            "<a href='/edit'>edit</a><span>]</span></span>"
            "</div><p>Body prose that is long enough to be extracted.</p></body></html>"
        )
        self.assertNotIn("edit", doc.markdown().split("Body prose")[0])
        self.assertIn("Body prose", doc.text())

    def test_jump_link_removed(self):
        doc = htmltext.extract(
            "<html><body><a class='mw-jump-link' href='#body'>Jump to content</a>"
            "<p>Actual article text that matters.</p></body></html>"
        )
        self.assertNotIn("Jump to content", doc.text())

    def test_inline_container_stays_on_one_line(self):
        """'date · tag1, tag2' must not split into separate paragraphs."""
        doc = htmltext.extract(
            "<html><body><div class='beat-meta'>"
            "<a href='/d'>27th Nov</a> &middot; "
            "<a href='/t1'>tag1</a>, <a href='/t2'>tag2</a>"
            "</div><p>Following prose that is long enough.</p></body></html>"
        )
        markdown = doc.markdown()
        self.assertIn("[27th Nov](/d) · [tag1](/t1), [tag2](/t2)", markdown)
        # The middot must not sit alone on its own line.
        self.assertNotIn("\n·\n", markdown)


    def test_headline_links_are_not_discarded(self):
        """A story headline is 100% link text by nature.

        Dropping it because the prose-minus-link-density rule dislikes
        links loses exactly the information a reader came for.
        """
        doc = htmltext.extract(
            "<html><body><table>"
            "<tr><td class='title'><span class='titleline'>"
            "<a href='/item?id=1'>A real story headline worth reading</a>"
            "</span></td>"
            "<td class='subtext'><a href='/u'>author</a> "
            "<a href='/c'>some comments</a></td></tr>"
            "</table></body></html>"
        )
        self.assertIn("real story headline", doc.text())

    def test_navigation_block_still_discarded(self):
        """Many short links read as navigation, not headlines."""
        doc = htmltext.extract(
            "<html><body>"
            "<div class='nav'><a href='/1'>One</a><a href='/2'>Two</a>"
            "<a href='/3'>Three</a><a href='/4'>Four</a></div>"
            "<p>Real article content that is long enough to be extracted.</p>"
            "</body></html>"
        )
        self.assertIn("Real article content", doc.text())
        self.assertNotIn("Four", doc.text())


    def test_marked_body_beats_the_whole_page(self):
        """A site that marks its article body wins over a length score.

        GitHub's issue page has more navigation text than issue text, so
        the chrome wins on length unless the marker is respected.
        """
        doc = htmltext.extract(
            "<html><body><div class='application-main'>"
            + "<nav><a href='/a'>Nav</a></nav>" * 30
            + "<div data-testid='markdown-body' class='markdown-body'>"
            "<p>The actual issue body, which is what the reader came for, "
            "and which the site itself marks as the body of the issue.</p>"
            "</div></div></body></html>"
        )
        self.assertIn("actual issue body", doc.text())
        self.assertNotIn("Nav", doc.text())

    def test_semantic_main_beats_surrounding_chrome(self):
        """A page that puts the article in <main> is saying where it is.

        LWN's article body sits in <main> while the surrounding
        navigation is nearly as long; without this the reader gets a
        menu instead of the article.
        """
        doc = htmltext.extract(
            "<html><body><div class='middlecolumn'>"
            + "<a href='/a'>Log in</a> <a href='/b'>Subscribe</a> " * 40
            + "<main><p>The Internet Society has announced that the award "
            "has been given, for many efforts to improve the Internet.</p>"
            "</main></div></body></html>"
        )
        self.assertIn("Internet Society", doc.text())
        self.assertNotIn("Subscribe", doc.text())


class TestUtilityClassNames(unittest.TestCase):
    """Utility-class frameworks must not lose the whole article.

    Tailwind and friends generate names like "lg:grid-cols-sidebar-content"
    for the *content wrapper*. Splitting such a name on "-" invents the
    token "sidebar", which made the tool delete the entire article while
    reporting success.
    """

    def test_utility_class_with_noise_word_is_not_chrome(self):
        doc = htmltext.extract(
            "<html><body>"
            "<div class='grid grid-cols-only-content lg:grid-cols-sidebar-content "
            "2xl:grid-cols-sidebar-content-toc'>"
            "<p>Real documentation content that is long enough to score well "
            "and to survive the noise stripping pass.</p>"
            "</div></body></html>"
        )
        self.assertIn("Real documentation content", doc.text())
        self.assertGreater(len(doc.text()), 40)

    def test_compound_class_with_comment_word_is_not_chrome(self):
        doc = htmltext.extract(
            "<html><body>"
            "<div class='comment-list'>"
            "<p>Article text that must survive because the class name is a "
            "compound word rather than the word comment itself.</p>"
            "</div></body></html>"
        )
        self.assertIn("Article text that must survive", doc.text())

    def test_plain_sidebar_class_is_still_chrome(self):
        doc = htmltext.extract(
            "<html><body>"
            "<div class='sidebar'><p>Sidebar blurb that is fairly long indeed.</p></div>"
            "<div class='post-content'><p>Article text that matters a lot here.</p></div>"
            "</body></html>"
        )
        self.assertIn("Article text", doc.text())
        self.assertNotIn("Sidebar blurb", doc.text())

    def test_noise_stripping_never_empties_the_article(self):
        """A heuristic that deletes everything must be rolled back."""
        doc = htmltext.extract(
            "<html><body>"
            "<div class='comment'>"
            "<p>Text that must not be lost because its wrapper looks like "
            "chrome but holds the only content on the page.</p>"
            "</div></body></html>"
        )
        self.assertIn("must not be lost", doc.text())

    def test_comment_metadata_is_kept(self):
        """'comhead' holds the author and date; it is not chrome."""
        doc = htmltext.extract(
            "<html><body><table><tr><td>"
            "<span class='comhead'>someuser on July 15</span>"
            "<div class='commtext'>The comment body.</div>"
            "</td></tr></table></body></html>"
        )
        self.assertIn("someuser", doc.text())
        self.assertIn("comment body", doc.text())


class TestRendering(unittest.TestCase):
    def test_markdown_links(self):
        doc = htmltext.extract(
            '<html><body><p>Go <a href="https://x.com">here</a> now.</p></body></html>'
        )
        self.assertIn("[here](https://x.com)", doc.markdown())

    def test_markdown_emphasis(self):
        doc = htmltext.extract("<html><body><p><strong>bold</strong> and <em>soft</em></p></body></html>")
        self.assertIn("**bold**", doc.markdown())
        self.assertIn("*soft*", doc.markdown())

    def test_code_block_preserved(self):
        doc = htmltext.extract(
            "<html><body><pre><code>def f():\n    return 1</code></pre></body></html>"
        )
        self.assertIn("def f():", doc.markdown())
        self.assertIn("```", doc.markdown())

    def test_headings(self):
        doc = htmltext.extract("<html><body><h2>Section</h2><p>Body.</p></body></html>")
        self.assertIn("## Section", doc.markdown())

    def test_list(self):
        doc = htmltext.extract(
            "<html><body><ul><li>alpha</li><li>beta</li></ul></body></html>"
        )
        self.assertIn("- alpha", doc.markdown())
        self.assertIn("- beta", doc.markdown())


class TestFeed(unittest.TestCase):
    def test_rss(self):
        xml = """<?xml version="1.0"?>
        <rss version="2.0"><channel><title>Feed</title><link>https://e.com</link>
        <description>Desc</description>
        <item><title>Item One</title><link>https://e.com/1</link>
        <description>Summary one</description><pubDate>Sat, 28 Nov 2026 10:00:00 +0000</pubDate>
        </item></channel></rss>"""
        feed = fetchmod.parse_feed(xml)
        self.assertEqual(feed.title, "Feed")
        self.assertEqual(len(feed.items), 1)
        self.assertEqual(feed.items[0].title, "Item One")
        self.assertEqual(feed.items[0].link, "https://e.com/1")
        self.assertIn("Summary one", feed.items[0].summary)

    def test_atom(self):
        xml = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom"><title>Atom Feed</title>
        <entry><title>Entry One</title>
        <link rel="alternate" href="https://a.com/1"/>
        <summary>Atom summary</summary>
        <updated>2026-11-28T10:00:00Z</updated></entry></feed>"""
        feed = fetchmod.parse_feed(xml)
        self.assertEqual(feed.title, "Atom Feed")
        self.assertEqual(len(feed.items), 1)
        self.assertEqual(feed.items[0].link, "https://a.com/1")

    def test_malformed_feed(self):
        feed = fetchmod.parse_feed("not xml at all <<<")
        self.assertEqual(feed.items, [])

    def test_bare_ampersand_does_not_kill_feed(self):
        """One unescaped & must not cost every item in the feed."""
        xml = """<?xml version="1.0"?>
        <rss version="2.0"><channel><title>F</title>
        <item><title>Tom & Jerry</title><link>https://e.com/1</link></item>
        <item><title>Second</title><link>https://e.com/2</link></item>
        </channel></rss>"""
        feed = fetchmod.parse_feed(xml)
        self.assertEqual(len(feed.items), 2)
        self.assertEqual(feed.items[0].title, "Tom & Jerry")

    def test_existing_entities_are_not_double_escaped(self):
        xml = """<?xml version="1.0"?>
        <rss version="2.0"><channel><title>F</title>
        <item><title>Tom &amp; Jerry</title><link>https://e.com/1</link></item>
        </channel></rss>"""
        feed = fetchmod.parse_feed(xml)
        self.assertEqual(feed.items[0].title, "Tom & Jerry")

    def test_numeric_entity_preserved(self):
        xml = """<?xml version="1.0"?>
        <rss version="2.0"><channel><title>F</title>
        <item><title>Caf&#233;</title><link>https://e.com/1</link></item>
        </channel></rss>"""
        feed = fetchmod.parse_feed(xml)
        self.assertEqual(feed.items[0].title, "Café")

    def test_control_characters_removed(self):
        xml = "<?xml version=\"1.0\"?><rss version=\"2.0\"><channel><title>F</title>" \
              "<item><title>Bad\x07 Title</title><link>https://e.com/1</link></item>" \
              "</channel></rss>"
        feed = fetchmod.parse_feed(xml)
        self.assertEqual(len(feed.items), 1)
        self.assertNotIn("\x07", feed.items[0].title)

    def test_html_in_description_is_stripped(self):
        xml = """<?xml version="1.0"?>
        <rss version="2.0"><channel><title>F</title>
        <item><title>T</title><link>https://e.com/1</link>
        <description>&lt;p&gt;Hello &lt;strong&gt;world&lt;/strong&gt; text&lt;/p&gt;</description>
        </item></channel></rss>"""
        feed = fetchmod.parse_feed(xml)
        summary = feed.items[0].summary
        self.assertIn("Hello world text", summary)
        self.assertNotIn("<p>", summary)
        self.assertNotIn("&lt;", summary)

    def test_plain_description_unchanged(self):
        xml = """<?xml version="1.0"?>
        <rss version="2.0"><channel><title>F</title>
        <item><title>T</title><link>https://e.com/1</link>
        <description>Just plain text</description></item></channel></rss>"""
        feed = fetchmod.parse_feed(xml)
        self.assertEqual(feed.items[0].summary, "Just plain text")


class TestCleanSummary(unittest.TestCase):
    def test_hn_boilerplate_removed(self):
        raw = (
            "Article URL: https://example.com/a Comments URL: "
            "https://news.ycombinator.com/item?id=1"
        )
        cleaned = storemod.clean_summary(raw)
        self.assertNotIn("Article URL", cleaned)
        self.assertNotIn("Comments URL", cleaned)

    def test_repeated_boilerplate_removed(self):
        raw = (
            "Article URL: https://example.com/a Comments URL: https://x.com/1 "
            "Article URL: https://example.com/a"
        )
        cleaned = storemod.clean_summary(raw)
        self.assertNotIn("Article URL", cleaned)

    def test_real_summary_kept(self):
        raw = "Release: datasette-charts 0.4a0 The new plugin has its own hook."
        self.assertEqual(storemod.clean_summary(raw), raw)

    def test_empty(self):
        self.assertEqual(storemod.clean_summary(""), "")


class TestCliBehaviour(unittest.TestCase):
    def test_empty_body_is_reported_not_silently_empty(self):
        """A page with no extractable text must not look like a success."""
        import contextlib
        import io
        from mote_tools import cli

        class FakeArgs:
            url = "https://example.com/"
            timeout = 30
            format = "auto"
            title = False
            url_out = False
            limit = 20
            summary = 0

        class FakeResponse:
            ok = True
            status = 200
            html = "<html><body><nav><a href='/x'>Menu</a></nav></body></html>"
            content_type = "text/html"
            final_url = "https://example.com/"
            url = "https://example.com/"
            headers = {}
            is_pdf = False

        original = cli.fetchmod.fetch
        cli.fetchmod.fetch = lambda url, **kwargs: FakeResponse()
        try:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = cli._cmd_read(FakeArgs())
            self.assertEqual(code, 1)
            self.assertIn("no readable text", err.getvalue())
        finally:
            cli.fetchmod.fetch = original

    def test_format_flag_is_not_a_noop(self):
        """--format was documented but never used."""
        from mote_tools.cli import _render_body

        class FakeDoc:
            def text(self):
                return "Plain text body. " * 40

            def markdown(self):
                return "**Plain** text body. " * 40

        doc = FakeDoc()
        self.assertNotEqual(_render_body(doc, "markdown"), _render_body(doc, "text"))
        self.assertIn("**Plain**", _render_body(doc, "markdown"))
        self.assertNotIn("**Plain**", _render_body(doc, "text"))

    def test_auto_prefers_markdown_for_long_pages(self):
        from mote_tools.cli import _render_body

        class FakeDoc:
            def text(self):
                return "body " * 200

            def markdown(self):
                return "**body** " * 200

        self.assertEqual(_render_body(FakeDoc(), "auto"), FakeDoc().markdown())

    def test_scheme_is_added_to_bare_hostnames(self):
        from mote_tools.fetch import normalize_input_url

        self.assertEqual(normalize_input_url("example.com"), "https://example.com")
        self.assertEqual(
            normalize_input_url("http://example.com"), "http://example.com"
        )
        self.assertEqual(
            normalize_input_url("https://example.com/x"), "https://example.com/x"
        )

    def test_empty_url_raises_cleanly(self):
        from mote_tools.fetch import FetchError, normalize_input_url

        with self.assertRaises(FetchError):
            normalize_input_url("  ")

    def test_response_ok_handles_missing_status(self):
        from mote_tools.fetch import Response

        resp = Response(url="x")
        resp.status = None
        self.assertFalse(resp.ok)

    def test_meta_refresh_target_is_found(self):
        from mote_tools.fetch import _meta_refresh_target

        html = (
            '<html><head><meta http-equiv="refresh" content="0; url=https://example.com/real">'
            "</head><body>Click here</body></html>"
        )
        self.assertEqual(
            _meta_refresh_target(html), "https://example.com/real"
        )

    def test_no_meta_refresh_gives_empty_string(self):
        from mote_tools.fetch import _meta_refresh_target

        self.assertEqual(_meta_refresh_target("<html><body>hi</body></html>"), "")

    def test_url_with_space_is_encoded_not_crashed(self):
        from mote_tools.fetch import sanitize_url

        result = sanitize_url("hello world")
        self.assertNotIn(" ", result)
        self.assertTrue(result.startswith("https://"))

    def test_url_with_non_ascii_is_encoded(self):
        from mote_tools.fetch import sanitize_url

        result = sanitize_url("https://example.com/中文")
        self.assertNotIn("中", result)
        self.assertTrue(result.startswith("https://example.com/"))

    def test_plain_url_is_untouched_by_sanitizing(self):
        from mote_tools.fetch import sanitize_url

        self.assertEqual(
            sanitize_url("https://example.com/a/b?c=d"),
            "https://example.com/a/b?c=d",
        )

    def test_pdf_body_is_detected(self):
        from mote_tools.fetch import Response

        resp = Response(url="x", html="%PDF-1.6\nbinary junk")
        self.assertTrue(resp.is_pdf)

    def test_pdf_content_type_is_detected(self):
        from mote_tools.fetch import Response

        resp = Response(url="x", html="something", content_type="application/pdf")
        self.assertTrue(resp.is_pdf)

    def test_text_body_is_not_pdf(self):
        from mote_tools.fetch import Response

        resp = Response(url="x", html="Just an ordinary readable article body.")
        self.assertFalse(resp.is_pdf)


class TestFeedDetection(unittest.TestCase):
    def test_xml_content_type_is_feed(self):
        from mote_tools.cli import _looks_like_feed
        from mote_tools.fetch import Response

        resp = Response(url="https://x", content_type="application/rss+xml; charset=utf-8")
        self.assertTrue(_looks_like_feed(resp))

    def test_html_content_type_is_not_feed(self):
        from mote_tools.cli import _looks_like_feed
        from mote_tools.fetch import Response

        resp = Response(url="https://x", content_type="text/html")
        self.assertFalse(_looks_like_feed(resp))

    def test_rss_body_is_feed_even_without_content_type(self):
        from mote_tools.cli import _looks_like_feed
        from mote_tools.fetch import Response

        resp = Response(url="https://x", html="<?xml version='1.0'?><rss version='2.0'></rss>")
        self.assertTrue(_looks_like_feed(resp))

    def test_atom_body_is_feed(self):
        from mote_tools.cli import _looks_like_feed
        from mote_tools.fetch import Response

        resp = Response(url="https://x", html='<feed xmlns="http://www.w3.org/2005/Atom"></feed>')
        self.assertTrue(_looks_like_feed(resp))

    def test_html_page_is_not_feed(self):
        from mote_tools.cli import _looks_like_feed
        from mote_tools.fetch import Response

        resp = Response(url="https://x", html="<html><body><p>hi</p></body></html>")
        self.assertFalse(_looks_like_feed(resp))


if __name__ == "__main__":
    unittest.main(verbosity=2)
