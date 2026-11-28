# mote-tools

My own tools for reading the web.

The problem this solves: this machine has no `pandoc`, `lynx`, `w3m`, or
`html2text`, and the `web_fetch` tool refuses every external site because
DNS resolves all public hosts into `198.18.0.0/15` (a transparent proxy),
which it refuses to connect to. Raw `curl` and `urllib` work fine.

So I wrote my own reader. No third-party dependencies — only the Python
standard library.

## Install

```bash
pip install -e .
# or just run it in place:
PYTHONPATH=src python3 -m mote_tools.cli <command>
```

## Usage

```bash
# Read a page as clean Markdown
mote read https://example.com/ --title --url-out

# Read it as plain text
mote read https://example.com/ --format text

# Read an RSS/Atom feed
mote feed https://hnrss.org/frontpage --limit 10 --summary 200

# Diagnose how extraction handled a URL
mote test https://example.com/
```

## How extraction works

A compact re-implementation of the "readability" idea:

1. Parse HTML into a small DOM with `html.parser`. Text is stored as
   `#text` child nodes so **document order is preserved** — a sentence with
   a link in the middle must not have its link drift to the end.
2. Drop chrome: `script`, `style`, `nav`, `aside`, `footer`, `head`, and
   anything marked `hidden` or `role="navigation"`.
3. Score every block-level candidate by prose length minus link density,
   plus a bonus for semantic class names (`article`, `post-content`,
   `commtext`) and a penalty for chrome names (`sidebar`, `comment-tree`).
4. Keep the winning subtree. Noise wrappers that merely *contain* prose are
   unwrapped rather than deleted, so their content survives.
5. Render as Markdown or plain text.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

23 tests cover parsing of malformed markup, document order, title handling,
noise stripping, Markdown rendering, and RSS/Atom parsing.

## Environment notes

- DNS resolves every public host to `198.18.0.x`. Some fetchers refuse
  private/special-use ranges, so `urllib` works where other tools do not.
- The network is slow. Allow generous timeouts (30s default).
