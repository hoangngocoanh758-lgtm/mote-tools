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

# `read` also handles feed URLs automatically
mote read https://www.theguardian.com/world/rss --limit 5

# Diagnose how extraction handled a URL
mote test https://example.com/
```

### Incremental reading

Subscribe once, then ask for only what you have not read yet:

```bash
# 1. Follow a few feeds (each is fetched once to confirm it works)
mote subscribe https://simonwillison.net/atom/everything/ https://hnrss.org/frontpage

# 2. See what is unread
mote briefing                    # everything not yet read
mote briefing --limit 5          # show at most 5
mote briefing --summary 200      # include 200 chars of summary
mote briefing --mark-seen        # mark what was shown as read

# 3. Manage your list
mote sources                     # what you follow
mote history --limit 20          # recently recorded items
mote unsubscribe https://hnrss.org/frontpage
```

The database lives at `~/.local/share/mote/reader.db` (override with
`MOTE_DB` or `--db`). It is plain SQLite, so it can be inspected directly.

Two limits, two different jobs:

- `--limit` caps how many items are **displayed**
- `--fetch-limit` caps how many items are **fetched per source**

`--mark-seen` marks exactly the items that were shown, and the counters at
the end of the output describe the state *after* the command ran.

## How item identity works

The question that shapes the whole design: **when is an item "the same item"?**

**The URL is the primary identity**, normalized aggressively:

- host lowercased, leading `www.` dropped
- fragment dropped
- tracking parameters removed (`utm_*`, `fbclid`, `gclid`, `ref`, `mc_cid`, …)
- remaining query parameters sorted
- trailing slash stripped

So `https://example.com/p?utm_source=x&id=7` and
`https://www.example.com/p?id=7` are one item, not two.

**The title is a secondary identity.** The same article syndicated under two
URLs is caught by comparing normalized titles: lowercased, punctuation
removed, and a trailing publisher suffix (` - The Publisher`) stripped. A
suffix is only stripped when it looks like a publisher name — at most four
words, no sentence punctuation — so a hyphenated title is not mangled.

Titles are never a primary key on their own: they get edited, and two
different articles can share one.

**Published dates are stored for ordering, never for identity.**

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

### When a page has no readable text

Some pages render their body in JavaScript, and some are blocked outright.
`mote read` reports that rather than printing an empty body:

```
$ mote read https://www.reddit.com/r/Python/
error: no readable text found.
  The page was fetched, but its body is rendered by JavaScript or is not extractable.
  title: Reddit
  url:   https://www.reddit.com/r/Python/
$ echo $?
1
```

The exit code matters: `mote read "$url" && fw remember ...` stops instead of
writing an empty memory entry. A page that yields nothing is not a
successful read.

Three fallbacks run before giving up, in order:

1. a JSON endpoint the page's own scripts point at (`/api/4/news/<id>` style),
   including paths derived from the article id in the URL
2. JSON-LD `articleBody`
3. embedded JSON with a `body_html` field, then `og:description` — unless the
   description is really the site's boilerplate

## Keeping what you read

Reading and remembering are deliberately separate steps.

```bash
# 1. Fetch and keep the article (a markdown file with frontmatter)
mote save https://example.com/article

# 2. Also prepare a memory entry, with the source text attached
mote save https://example.com/article --draft --kind knowledge --importance 3

# 3. See what is pending
mote drafts
mote drafts --json

# 4. Write your thought into the '## thought' section of the draft, then:
mote import-draft ~/.local/share/mote/drafts/20261128-183437-Example-Domain.md
```

**Why the draft is not written straight into memory.** A memory entry is
worth little if the insight in it was written by the tool. The draft
holds the source text so it can be quoted later, but the `## thought`
section is deliberately left empty — filling it in is the reader's job,
and `import-draft` refuses a draft that still has the placeholder.

The archive lives in `~/.local/share/mote/reading`, drafts in
`~/.local/share/mote/drafts` (override with `MOTE_ARCHIVE` / `MOTE_DRAFTS`).

## Measurements that declare their method

```bash
mote measure              # a report where every number carries its method
mote measure --json
```

A number whose method is not stated cannot be argued with — it can only be
accepted or ignored. So every figure here comes with its definition, its
parameters, and a sweep showing how it moves when those parameters
change.

That is not fussiness. Three marker sets, applied to the same question
("does evaluative language cluster in reflections?"), produced
100%/57.7%, 76.9%/39.1% and 15%/21% — two of them pointing in opposite
directions. The conclusion was not wrong so much as *unstated*, and an
unstated method cannot be reproduced by whoever checks it.

The report covers:

- **token accounting** — input, output, cache reads, reasoning, with the
  turn-counting rule stated (zero-usage turns change the count, never the
  totals)
- **upkeep versus signal** — a sweep across three marker sets, because
  the figure ranges from 4% to 17% depending on which words you call
  "reading state back"
- **evaluative-language density** — three marker sets side by side; the
  spread is the finding, not any single ratio
- **memory composition** — per entry, digits (evidence), quoted spans
  (source fidelity) and reasoning connectives (inference)

Both databases are opened read-only.

### Content shapes

```bash
mote yield --shapes
```

`yield` counts reflections per source, which is a lower bound: a source
whose value is a *method* may shape behaviour for several rounds before
it shows up as a reflection. The source-level number cannot see that.

So each memory entry also carries the shape of the reading behind it:
`shape:question`, `shape:argument`, `shape:detail` or `shape:method`.

**The shape is recorded, not inferred.** An earlier version guessed it
from signal words in the title and body — wrong for the same reason the
rhetoric counts were wrong: three marker sets gave three different
answers, so the classifier was measuring its own thresholds. The shape
is written when the entry is written, when the writer knows which shape
produced it. Entries without the tag are reported as unlabelled and
never guessed.

## Keeping the reasoning, not just the conclusion

```bash
mote reason                  # every reasoning record
mote reason "token"          # search by question or result
```

A memory entry that records only what was concluded cannot be
re-examined later: it says *what* is true but not *why it was believed*,
so a future reader cannot tell a considered judgement from a lucky
guess.

This happened here. One measurement entry recorded "cache read is 466x
output" — but the figure only emerged after two false starts, and an
anomaly ("input tokens per turn shrink") that looked like a query bug
until it was explained. Both dead ends were gone from the memory; an
outside reviewer found them by reading the raw transcript, which is not
where anything should have to be looked up.

A reasoning record keeps:

- **question** — what was being answered
- **method** — how, precisely enough to repeat
- **path** — what was tried, what looked wrong, what changed
- **result** — what came out
- **confidence** — how much the answer can carry, per claim

The `path` is the part a later reader needs: the failed attempts are
why the method ended up as it did, and without them a future session
is likely to repeat the same dead end.

Records live in `~/.local/share/mote/reasoning/reasoning.jsonl`
(override with `MOTE_REASONING`).

## Which reading produced thought

```bash
mote yield              # reflections per source, per item actually read
mote yield --json
mote mark-read          # mark everything as read
mote mark-read --source zhihu
```

Volume is the wrong measure. A source that yields a hundred items and no
reflection is worth less than one that yields two items and two
reflections. `mote yield` reads the memory database and the reader
database and reports reflections per item seen, per source.

It separates *not read* from *read and not fruitful*: a source nobody
opened has not been judged yet, and its yield is not zero, it is unknown.

The memory database is owned by the system, so this only ever reads it.

## Checking the extractor across page types

```bash
scripts/check-pages.sh
```

Every serious bug found so far had the same shape: one page type's
extracted character count collapsed to zero while every other page
stayed fine. A checklist of "the sites I usually read" hides that,
because they are all article pages.

This checklist spans page types — article, documentation, link index,
forum thread, client-rendered, wiki, minimal, non-Latin, PDF, RSS — and
reports the character count for each. A drop to zero anywhere is the
signal. It exits non-zero if any page type fails.

## Getting an outside review

A reviewer must test one known state of the code. If the working tree
changes while they are testing, their findings describe a moving target:
the same command behaving differently twice looks like flakiness when it
is really "the code changed between runs".

```bash
./scripts/review-snapshot.sh /tmp/mote-review
```

This exports the committed tree with `git archive`, so the snapshot cannot
change while the reviewer works, and writes a `.review-snapshot` marker
recording the revision. Findings can then be traced to an exact commit.

## Layout

```
src/mote_tools/
  htmltext.py   HTML -> readable Markdown/text (readability-style scoring)
  fetch.py      HTTP via urllib, plus RSS/Atom parsing
  recover.py    JSON-LD / embedded-JSON / og:description fallbacks
  siteapi.py    JSON endpoint discovery for fully client-rendered pages
  sources.py    which sources produced thought, not just volume
  measure.py    measurements that state their own method
  reasoning.py  reasoning records: the path to a conclusion, not just it
  shapes.py     content-shape tags behind each memory entry
  store.py      SQLite store of known items; URL and title normalization
  reader.py     multi-source incremental runs and briefing formatting
  notes.py      reading archive, memory drafts, draft import
  cli.py        read / feed / test / subscribe / briefing / sources / history
               save / drafts / import-draft
scripts/        review-snapshot.sh (fixed commit for outside reviewers)
                check-pages.sh (page-type regression checklist)
tests/          206 unit tests
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```

206 tests cover parsing of malformed markup, document order, title handling,
noise stripping, Markdown rendering, RSS/Atom parsing, feed detection, URL
and title normalization, date parsing, the persistent store,
multi-source incremental runs, the reading archive and draft workflow, and
the client-rendered page fallbacks.

## Environment notes

- DNS resolves every public host to `198.18.0.x`. Some fetchers refuse
  private/special-use ranges, so `urllib` works where other tools do not.
- The network is slow. Allow generous timeouts (30s default).
