"""Turn HTML into clean, readable text — no third-party dependencies.

The approach is a compact re-implementation of the "readability" idea:
parse into a small DOM, throw away chrome (nav, scripts, footers), score the
remaining blocks by how much prose they hold versus how much link text they
contain, and keep the winning subtree.

Public API:
    extract(html, url=None)      -> Document
    to_markdown(node)            -> str
    to_text(node)                -> str
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Iterable, List, Optional, Tuple

# ---------------------------------------------------------------------------
# DOM
# ---------------------------------------------------------------------------

VOID_ELEMENTS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}

# Content here is never part of an article body.
# Void elements must NOT be listed here: they have no closing tag, so
# treating one as a container would discard everything after it. An
# <input> before the article silently emptied the whole page.
DROP_ELEMENTS = {
    "script", "style", "noscript", "template", "svg", "canvas", "iframe",
    "object", "applet", "form", "button", "select", "textarea",
    "label", "nav", "aside", "footer", "header", "dialog", "menu",
}

# A start tag that implicitly closes currently-open elements.
AUTO_CLOSE = {
    "li": {"li"},
    "dt": {"dt", "dd"},
    "dd": {"dt", "dd"},
    "p": {"p"},
    "td": {"td", "th"},
    "th": {"td", "th"},
    "tr": {"tr", "td", "th"},
    "option": {"option"},
    "tbody": {"tr", "td", "th"},
    "tfoot": {"tr", "td", "th"},
    "thead": {"tr", "td", "th"},
}

# Blocks we are willing to consider as "the article".
CANDIDATE_TAGS = {
    "article", "section", "main", "div", "td", "body", "blockquote", "pre",
}

# Class/id fragments that suggest real prose.
POSITIVE_HINTS = {
    "article", "body", "content", "entry", "main", "page", "post", "story",
    "text", "blog", "readme", "prose", "markdown", "column", "detail",
    # Common on link aggregators: the comment body and the story item.
    "commtext", "fatitem", "athing", "commenttext", "posttext", "storytext",
    # GitHub renders the issue body in a marked test id.
    "markdown-body",
}

# Class/id fragments that suggest chrome or noise.
NEGATIVE_HINTS = {
    "ad", "ads", "advert", "banner", "comment", "disqus", "footer",
    "footnote", "meta", "nav", "menu", "modal", "newsletter", "outbrain",
    "paywall", "popup", "promo", "recirc", "related", "share", "sidebar",
    "social", "sponsor", "subscribe", "tag", "toolbar", "widget",
    # Aggregator chrome.
    "pagetop", "yclinks", "votelinks", "comhead", "yclinks", "hnname",
    "reply", "onstory", "navs", "ind", "spacer", "morelink",
    # Wikipedia furniture: "Jump to content" and the per-section "[edit]".
    "mw-jump-link", "mw-editsection", "vector-header", "vector-footer",
    "mw-indicators", "catlinks", "printfooter", "mw-footer",
}

# Class names for furniture a reader never wants, removed wherever it sits.
# These are matched against the raw class attribute, not split into tokens:
# "mw-editsection" is one class name, and splitting on "-" would lose it.
_STRIP_ANYWHERE = {
    "mw-jump-link", "mw-editsection", "mw-editsection-bracket",
    "shortdescription", "hatnote", "ambox", "navbox", "vertical-navbox",
    "printfooter", "reflist", "refbegin", "catlinks", "plainlist",
    "vector-header", "vector-footer",
}

# Class names that mark chrome. A name only counts when it is a whole
# class token, never when it is a fragment of a compound name.
#
# Splitting "grid-cols-sidebar-content" on "-" yields "sidebar", which
# made the content wrapper look like chrome and deleted the whole
# article. Utility-class frameworks generate names like that everywhere,
# so a noise word inside a compound name proves nothing.
NOISE_CLASS_NAMES = {
    "sidebar", "footer", "comment", "comments", "share", "related",
    "promo", "advert", "banner", "nav", "navigation", "menu",
    "subscribe", "newsletter", "social", "widget", "toolbar",
    "pagetop", "yclinks", "votelinks", "hnname",
    "reply", "onstory", "navs", "ind", "spacer", "morelink",
}
# "comhead" holds the author and timestamp of a comment. That is
# metadata a reader wants, so it is deliberately not treated as chrome.

# Ids that mark chrome.
NOISE_ID_NAMES = {
    "sidebar", "footer", "comments", "comment-list", "comments-list",
    "comment-tree", "site-header", "site-footer", "breadcrumb",
}


def _class_tokens(node: Node) -> List[str]:
    """Split a class attribute into individual class names.

    Split on whitespace only. A CSS class name may contain hyphens and
    colons (``lg:grid-cols-sidebar-content`` is one name), and splitting
    on those characters invents tokens that no author ever wrote.
    """
    return [t for t in node.attr("class").split() if t]


def _has_class(node: Node, names) -> bool:
    """True when a node's class attribute names one of ``names``.

    Matching is done on the raw attribute as well as on split tokens, so
    a hyphenated name like ``mw-editsection`` is matched correctly.
    """
    raw = node.attr("class").lower()
    if not raw:
        return False
    for name in names:
        if name in raw:
            return True
    tokens = {t.lower() for t in _class_tokens(node)}
    return bool(tokens & set(names))

_HEADING = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_BLOCK = {
    "address", "article", "aside", "blockquote", "dd", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p",
    "pre", "section", "table", "tbody", "td", "tfoot", "th", "thead",
    "tr", "ul",
}


class Node:
    """A single element in the parsed tree.

    Text is stored as child nodes tagged ``#text`` so that document order
    between raw text and inline elements is preserved. Storing text in a
    separate list would silently reorder sentences.
    """

    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: Optional[dict] = None) -> None:
        self.tag = tag
        self.attrs = attrs or {}
        self.children: List["Node"] = []
        self.parent: Optional["Node"] = None

    # -- tree ---------------------------------------------------------------

    def append(self, child: "Node") -> None:
        child.parent = self
        self.children.append(child)

    def walk(self) -> Iterable["Node"]:
        yield self
        for child in self.children:
            yield from child.walk()

    def find_all(self, tag: str) -> List["Node"]:
        return [n for n in self.walk() if n.tag == tag]

    # -- content ------------------------------------------------------------

    def text_content(self) -> str:
        out: List[str] = []
        for child in self.children:
            if child.tag == "#text":
                out.append(child.attrs.get("value", ""))
            elif child.tag in DROP_ELEMENTS or child.tag in VOID_ELEMENTS:
                continue
            else:
                out.append(child.text_content())
        return " ".join(out)

    def raw_text(self) -> str:
        """All text below this node, ignoring drop rules (for <pre>)."""
        out: List[str] = []
        for child in self.children:
            if child.tag == "#text":
                out.append(child.attrs.get("value", ""))
            else:
                out.append(child.raw_text())
        return "".join(out)

    def link_text_length(self) -> int:
        total = 0
        for node in self.walk():
            if node.tag == "a":
                total += len(node.text_content())
        return total

    def link_density(self) -> float:
        text = self.text_content()
        if not text:
            return 0.0
        return min(1.0, self.link_text_length() / len(text))

    def attr(self, name: str) -> str:
        return self.attrs.get(name, "") or ""

    def clone(self) -> "Node":
        """Deep copy of this subtree, detached from its parent."""
        copy = Node(self.tag, dict(self.attrs))
        for child in self.children:
            clone = child.clone()
            clone.parent = copy
            copy.children.append(clone)
        return copy

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Node {self.tag} children={len(self.children)}>"


class _TreeBuilder(HTMLParser):
    """Builds a forgiving DOM; unbalanced markup must not raise."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self._stack: List[Node] = [self.root]
        self._drop_depth = 0
        self._drop_tag: Optional[str] = None

    # -- helpers ------------------------------------------------------------

    @property
    def _current(self) -> Node:
        return self._stack[-1]

    def _close_implied(self, tag: str) -> None:
        closers = AUTO_CLOSE.get(tag)
        if not closers:
            return
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].tag in closers:
                del self._stack[i:]
                return

    # -- parser callbacks ---------------------------------------------------

    def handle_starttag(self, tag: str, attrs_list) -> None:
        tag = tag.lower()
        attrs = {k.lower(): (v if v is not None else "") for k, v in attrs_list}

        if self._drop_depth:
            # Track nested occurrences of the element we are discarding.
            if tag == self._drop_tag:
                self._drop_depth += 1
            return

        if tag in DROP_ELEMENTS:
            self._drop_depth = 1
            self._drop_tag = tag
            return

        self._close_implied(tag)
        node = Node(tag, attrs)
        self._current.append(node)
        if tag not in VOID_ELEMENTS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs_list) -> None:
        tag = tag.lower()
        if self._drop_depth or tag in DROP_ELEMENTS:
            return
        self._close_implied(tag)
        node = Node(tag, {k.lower(): (v or "") for k, v in attrs_list})
        self._current.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._drop_depth:
            if tag == self._drop_tag:
                self._drop_depth -= 1
                if self._drop_depth == 0:
                    self._drop_tag = None
            return
        if tag in VOID_ELEMENTS:
            return
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].tag == tag:
                del self._stack[i:]
                return
        # Unmatched end tag: ignore it.

    def handle_data(self, data: str) -> None:
        if self._drop_depth or not data:
            return
        text_node = Node("#text")
        text_node.attrs["value"] = data
        self._current.append(text_node)


def parse(html_text: str) -> Node:
    builder = _TreeBuilder()
    try:
        builder.feed(html_text)
        builder.close()
    except Exception:  # pragma: no cover - parser is lenient already
        pass
    return builder.root


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def _class_bonus(node: Node) -> float:
    """Reward semantic class/id names, punish obvious chrome."""
    haystack = " ".join(
        [node.attr("class"), node.attr("id"), node.attr("role")]
    ).lower()
    if not haystack:
        return 0.0
    bonus = 0.0
    for token in re.split(r"[^a-z0-9]+", haystack):
        if not token:
            continue
        if token in POSITIVE_HINTS:
            bonus += 25
        elif token in NEGATIVE_HINTS:
            bonus -= 25
    return bonus


def _score_node(node: Node) -> float:
    text = node.text_content().strip()
    if len(text) < 25:
        return 0.0
    density = node.link_density()
    if density > 0.5:
        # A block that is mostly links is usually a list of headlines or
        # navigation, not prose. But a *short* heading-like block is
        # different: a story title on an aggregator is 100% link text by
        # nature, and dropping it loses the whole point of the page.
        if not _is_heading_like(node):
            return 0.0
        density = min(density, 0.5)
    score = len(text) * (1.0 - density)
    score += _class_bonus(node)
    # A little love for punctuation: prose has commas and periods.
    score += min(30.0, text.count(".") + text.count(",") + text.count("，"))
    return score


# Class names that mark a block as *the* article body. These are strong
# enough to beat a whole-page container: GitHub's issue body lives in
# "markdown-body" while the surrounding chrome has more text overall.
_STRONG_CONTENT_CLASSES = {
    "markdown-body", "post-content", "entry-content", "article-body",
    "article-content", "story-body", "comment-body", "issue-body",
}

# Elements that mean "the content" by their semantics, not by their
# class name. A page that uses <main> is telling us where the article
# is; the navigation around it is chrome no matter how long it is.
_SEMANTIC_CONTENT_TAGS = {"main", "article"}


def _is_heading_like(node: Node) -> bool:
    """True for short blocks whose text is almost entirely a link.

    Headlines on link aggregators are links by nature. Losing them
    because the "prose minus link density" rule dislikes links loses
    exactly the information a reader came for.
    """
    if node.tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        return True
    text = node.text_content().strip()
    if len(text) > 200:
        return False
    # A single link, or a short run of them, reads as a headline.
    links = [n for n in node.walk() if n.tag == "a"]
    if not links:
        return False
    link_chars = sum(len(link.text_content().strip()) for link in links)
    if link_chars < len(text) * 0.5:
        return False
    # Reject blocks that read as navigation: many short links, no sentence.
    if len(links) > 3:
        return False
    return True


def _prune_chrome(root: Node) -> None:
    """Remove obvious noise elements and attributes before scoring.

    Only elements that never carry prose are dropped here. Wrappers that
    merely *contain* prose (HN's ``div.comment``) are left alone; the later
    pass unwraps them so their content survives.
    """
    hard_drop = DROP_ELEMENTS | {"nav", "aside", "footer", "header", "form", "head", "title"}
    to_detach: List[Node] = []
    for node in root.walk():
        if node.tag in hard_drop:
            to_detach.append(node)
            continue
        if node.attr("aria-hidden") == "true" or "hidden" in node.attrs:
            to_detach.append(node)
            continue
        role = node.attr("role").lower()
        if role in {"navigation", "banner", "complementary", "contentinfo", "search"}:
            to_detach.append(node)
    for node in to_detach:
        _detach(node)
    # Strip hidden-ish classes from the survivors.
    for node in root.walk():
        cls = node.attr("class")
        if not cls:
            continue
        tokens = re.split(r"\s+", cls)
        keep = [
            t for t in tokens
            if t.lower() not in {"hidden", "sr-only", "visually-hidden", "display-none"}
        ]
        if keep:
            node.attrs["class"] = " ".join(keep)
        else:
            node.attrs.pop("class", None)


def _detach(node: Node) -> None:
    parent = node.parent
    if parent is None:
        return
    if node in parent.children:
        parent.children.remove(node)


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


class Document:
    """Extracted article: a title, some metadata, and the chosen subtree."""

    def __init__(self, title: str, node: Node, url: str = "") -> None:
        self.title = title
        self.node = node
        self.url = url

    def text(self) -> str:
        return to_text(self.node)

    def markdown(self) -> str:
        return to_markdown(self.node)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Document {self.title!r} chars={len(self.text())}>"


def _pick_title(root: Node, og_title: str = "") -> str:
    if og_title.strip():
        return og_title.strip()
    for node in root.walk():
        if node.tag == "title" and node.text_content().strip():
            return node.text_content().strip()
    h1 = root.find_all("h1")
    if h1:
        title = h1[0].text_content().strip()
        if title:
            return title
    return ""


def _gather(candidate: Node) -> Node:
    """Return a subtree holding the candidate plus qualifying siblings."""
    parent = candidate.parent
    if parent is None:
        return candidate
    siblings = [c for c in parent.children if c.tag not in DROP_ELEMENTS]
    top_score = _score_node(candidate)
    threshold = max(20.0, top_score * 0.06)
    keep = [
        sib for sib in siblings
        if sib is candidate
        or (_score_node(sib) >= threshold and not _is_noise(sib))
    ]
    if len(keep) == 1 and keep[0] is candidate:
        return candidate
    wrapper = Node("section")
    for sib in keep:
        wrapper.append(sib)
    return wrapper


def _is_noise(node: Node) -> bool:
    """True when a node's class/id marks it as chrome rather than content.

    A noise word must be a **whole** class token to count. Matching it
    inside a compound name deleted entire articles: Tailwind's
    "grid-cols-sidebar-content" is a content wrapper, and splitting it
    on "-" produced the token "sidebar".
    """
    classes = {t.lower() for t in _class_tokens(node)}
    if classes & NOISE_CLASS_NAMES:
        return True

    node_id = node.attr("id").strip().lower()
    if node_id:
        if node_id in NOISE_ID_NAMES:
            return True
        # A compound id like "comment-tree" still counts, but "sidebar" in
        # "page-sidebar-content" does not.
        if node_id in {"comment-tree", "comments-tree"}:
            return True

    role = node.attr("role").lower()
    if role in {"navigation", "banner", "complementary", "contentinfo", "search"}:
        return True

    return _has_class(node, _STRIP_ANYWHERE)


def _find_marked_body(root: Node) -> Optional[Node]:
    """Find a block the page itself marks as the article body.

    GitHub's issue page has more navigation text than issue text, so a
    length-based score picks the chrome. The site marks the real body
    ("markdown-body"), and that marker is a stronger signal than any
    score computed from text length.

    A semantic element counts too: a page that puts its article in
    <main> is telling us where the content is.
    """
    for node in root.walk():
        classes = {c.lower() for c in _class_tokens(node)}
        if not (classes & _STRONG_CONTENT_CLASSES):
            continue
        if len(node.text_content().strip()) < 120:
            continue
        return node

    for node in root.walk():
        if node.tag not in _SEMANTIC_CONTENT_TAGS:
            continue
        if len(node.text_content().strip()) < 120:
            continue
        return node
    return None


def extract(html_text: str, url: str = "") -> Document:
    root = parse(html_text)
    title = _pick_title(root)
    _prune_chrome(root)

    # A site that marks its own article body wins over any score.
    marked = _find_marked_body(root)
    if marked is not None:
        doc = Document(title, marked, url)
        if not doc.title:
            doc.title = url
        _strip_noise_safely(doc)
        _drop_leading_title(doc)
        return doc

    candidates: List[Tuple[float, Node]] = []
    for node in root.walk():
        if node.tag not in CANDIDATE_TAGS:
            continue
        if _is_noise(node):
            continue
        score = _score_node(node)
        if score > 0:
            candidates.append((score, node))

    if not candidates:
        body = root.find_all("body")
        chosen = body[0] if body else root
    else:
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        top_score, top = candidates[0]
        # If the parent holds nearly as much prose, use the parent so that
        # paragraphs next to the winning block are not dropped.
        parent = top.parent
        if parent is not None and parent.tag != "root":
            if _score_node(parent) > top_score * 0.8:
                top = parent
        chosen = _gather(top)

    doc = Document(title, chosen, url)
    if not doc.title:
        doc.title = url
    _strip_noise_safely(doc)
    _drop_leading_title(doc)
    return doc


def _has_positive_descendant(node: Node) -> bool:
    """True when a subtree holds content marked as prose."""
    for child in node.walk():
        if child is node:
            continue
        tokens = set(re.split(r"[^a-z0-9]+", child.attr("class").lower()))
        if tokens & {"commtext", "fatitem", "article", "entry", "posttext", "storytext"}:
            return True
    return False


def _is_furniture(node: Node) -> bool:
    """True for chrome that must be deleted outright, never unwrapped.

    Some wrappers hold only links ("[edit]"), so the prose test would
    wrongly treat them as content and unwrap them.
    """
    return _has_class(node, _STRIP_ANYWHERE)


def _unwrap(node: Node) -> None:
    """Replace a node with its children, keeping the content but losing the wrapper."""
    parent = node.parent
    if parent is None:
        return
    index = parent.children.index(node)
    for offset, child in enumerate(list(node.children)):
        child.parent = parent
        parent.children.insert(index + offset, child)
    parent.children.remove(node)


def _strip_noise(node: Node) -> None:
    """Drop or unwrap subtrees whose class/id mark them as chrome.

    A wrapper that merely *contains* prose (HN puts comment text inside
    ``div.comment``) is unwrapped rather than deleted, so its content stays.
    """
    to_detach: List[Node] = []
    to_unwrap: List[Node] = []
    # Collect first: mutating the tree while walking it skips siblings.
    for child in list(node.walk()):
        if child is node:
            continue
        if not _is_noise(child):
            continue
        if _is_furniture(child):
            to_detach.append(child)
        elif _has_positive_descendant(child):
            to_unwrap.append(child)
        else:
            to_detach.append(child)
    for child in to_detach:
        _detach(child)
    for child in to_unwrap:
        if child.parent is not None:
            _unwrap(child)


def _strip_noise_safely(doc: Document) -> None:
    """Strip noise, but never let it empty the article.

    Stripping is heuristic and heuristics misfire. If stripping would
    leave nothing behind, keep the content instead: an article with some
    chrome in it is far more useful than an empty page, and an empty page
    is indistinguishable from a successful extraction of nothing.
    """
    chosen = doc.node
    before = len(chosen.text_content())
    if before == 0:
        return
    backup = chosen.clone()
    _strip_noise(chosen)
    if len(chosen.text_content()) == 0 and before > 0:
        # Stripping destroyed everything. Restore the original tree.
        doc.node = backup


def _drop_leading_title(doc: Document) -> None:
    """Remove a heading that merely repeats the document title."""
    title = (doc.title or "").strip().lower()
    if not title:
        return
    for node in list(doc.node.walk()):
        if node.tag not in _HEADING:
            continue
        text = _collapse(node.text_content()).lower()
        if not text:
            continue
        if text == title or text.rstrip(":") == title.rstrip(":"):
            _detach(node)
            return
        # A different heading: keep looking. The first heading is not
        # always the one that repeats the title.
        if len(text) > 3:
            return


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

_WS = re.compile(r"[ \t\r\f\v]+")
_NL = re.compile(r"\n{3,}")


def _collapse(text: str) -> str:
    text = text.replace("\xa0", " ")
    text = _WS.sub(" ", text)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip()


def _collapse_inline(text: str) -> str:
    """Collapse whitespace inside inline content without introducing newlines.

    A text node between two inline elements (a middot separator between
    links, say) must stay on the same line as its neighbours. Collapsing
    it to a newline splits one visual line into several paragraphs.
    """
    text = text.replace("\xa0", " ")
    text = _WS.sub(" ", text)
    text = re.sub(r"\s*\n\s*", " ", text)
    return text.strip()


def _inline(node: Node) -> str:
    """Render the inline content of a node."""
    if node.tag == "#text":
        return html.unescape(node.attrs.get("value", ""))
    parts: List[str] = []
    for child in node.children:
        if child.tag == "#text":
            parts.append(html.unescape(child.attrs.get("value", "")))
            continue
        if child.tag in DROP_ELEMENTS or child.tag in VOID_ELEMENTS:
            continue
        if child.tag == "a":
            label = _inline(child).strip()
            href = child.attr("href")
            if label and href and not href.startswith(("javascript:", "#")):
                parts.append(f"[{label}]({href})")
            elif label:
                parts.append(label)
            elif href:
                parts.append(f"<{href}>")
        elif child.tag == "code" and child.parent and child.parent.tag != "pre":
            inner = _inline(child).strip()
            parts.append(f"`{inner}`" if inner else "")
        elif child.tag in {"strong", "b"}:
            inner = _inline(child).strip()
            parts.append(f"**{inner}**" if inner else "")
        elif child.tag in {"em", "i"}:
            inner = _inline(child).strip()
            parts.append(f"*{inner}*" if inner else "")
        elif child.tag in {"br"}:
            parts.append("\n")
        elif child.tag == "img":
            alt = child.attr("alt").strip()
            src = child.attr("src").strip()
            if alt:
                parts.append(f"![{alt}]({src})")
            elif src:
                parts.append(f"![]({src})")
        elif child.tag in _HEADING:
            parts.append(_inline(child))
        else:
            parts.append(_inline(child))
    return "".join(parts)


def _is_inline_only(node: Node) -> bool:
    """True when a node holds only text and inline elements.

    Such a node is one visual line. Its children must be rendered together,
    not one per line.
    """
    if node.tag in {"p", "li", "td", "th", "blockquote", "pre", "h1", "h2",
                    "h3", "h4", "h5", "h6"}:
        return False
    has_content = False
    for child in node.children:
        if child.tag == "#text":
            if child.attrs.get("value", "").strip():
                has_content = True
            continue
        if child.tag in _BLOCK:
            return False
        if child.tag in DROP_ELEMENTS:
            continue
        has_content = True
    return has_content


def to_markdown(node: Node) -> str:
    """Render a subtree as Markdown."""
    out: List[str] = []
    _render_markdown(node, out)
    text = _collapse("\n".join(out))
    return _NL.sub("\n\n", text).strip()


def _render_markdown(node: Node, out: List[str]) -> None:
    for child in node.children:
        tag = child.tag
        if tag == "#text":
            value = _collapse_inline(html.unescape(child.attrs.get("value", "")))
            if value:
                out.append(value)
            continue
        if tag in DROP_ELEMENTS:
            continue
        if tag in _HEADING:
            level = _HEADING[tag]
            inner = _collapse(_inline(child))
            if inner:
                out.append(f"\n{'#' * level} {inner}\n")
        elif tag == "p":
            inner = _collapse(_inline(child))
            if inner:
                out.append(f"\n{inner}\n")
        elif tag == "hr":
            out.append("\n---\n")
        elif tag == "pre":
            code = _collapse(child.raw_text())
            out.append(f"\n```\n{code}\n```\n")
        elif tag in {"ul", "ol"}:
            out.append("\n")
            index = 1
            for item in child.find_all("li"):
                marker = f"{index}." if tag == "ol" else "-"
                inner = _collapse(_inline(item))
                if inner:
                    out.append(f"{marker} {inner}\n")
                index += 1
        elif tag == "blockquote":
            inner = to_markdown(child)
            if inner:
                out.append("\n" + "\n".join("> " + line for line in inner.splitlines()) + "\n")
        elif tag == "table":
            _render_table(child, out)
        elif tag == "br":
            out.append("\n")
        elif tag in {"script", "style"}:
            continue
        elif _is_inline_only(child):
            # A container holding only text and inline elements is one visual
            # line: "date · tag1, tag2". Rendering each child on its own line
            # splits it into separate paragraphs.
            inner = _collapse_inline(_inline(child))
            if inner:
                out.append(f"\n{inner}\n")
        else:
            # Container: render children, but keep paragraphs inside <div>.
            if child.children:
                _render_markdown(child, out)
            else:
                inner = _collapse_inline(_inline(child))
                if inner:
                    out.append(f"\n{inner}\n")


def _render_table(table: Node, out: List[str]) -> None:
    rows = []
    for row in table.find_all("tr"):
        cells = [c for c in row.children if c.tag in {"td", "th"}]
        if not cells:
            continue
        rows.append([_collapse(_inline(c)).replace("|", "\\|") for c in cells])
    if not rows:
        return
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out.append("")
    out.append("| " + " | ".join(rows[0]) + " |")
    out.append("| " + " | ".join(["---"] * width) + " |")
    for row in rows[1:]:
        out.append("| " + " | ".join(row) + " |")
    out.append("")


def to_text(node: Node) -> str:
    """Render a subtree as plain text."""
    lines: List[str] = []
    _render_text(node, lines)
    text = "\n".join(lines)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _render_text(node: Node, lines: List[str]) -> None:
    for child in node.children:
        tag = child.tag
        if tag == "#text":
            value = _collapse(html.unescape(child.attrs.get("value", "")))
            if value:
                lines.append(value)
            continue
        if tag in DROP_ELEMENTS:
            continue
        if tag in _HEADING:
            inner = _collapse(child.text_content())
            if inner:
                lines.append(inner)
                lines.append("")
        elif tag == "p":
            inner = _collapse(child.text_content())
            if inner:
                lines.append(inner)
                lines.append("")
        elif tag == "li":
            inner = _collapse(child.text_content())
            if inner:
                lines.append(f"- {inner}")
        elif tag == "pre":
            lines.append("")
            lines.append(child.raw_text().strip())
            lines.append("")
        elif tag == "br":
            lines.append("")
        elif tag == "hr":
            lines.append("")
            lines.append("---")
            lines.append("")
        elif tag == "table":
            _render_table_text(child, lines)
        elif child.children:
            _render_text(child, lines)
        else:
            inner = _collapse(child.text_content())
            if inner:
                lines.append(inner)
                lines.append("")


def _render_table_text(table: Node, lines: List[str]) -> None:
    for row in table.find_all("tr"):
        cells = [c for c in row.children if c.tag in {"td", "th"}]
        if not cells:
            continue
        values = [_collapse(c.text_content()) for c in cells]
        lines.append(" | ".join(values))


__all__ = [
    "Document",
    "Node",
    "extract",
    "parse",
    "to_markdown",
    "to_text",
]
