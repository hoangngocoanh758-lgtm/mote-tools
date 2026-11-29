"""Command line entry point: `mote read <url>`, `mote feed <url>`."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from . import fetch as fetchmod
from . import htmltext
from . import notes as notesmod
from . import reader as readermod
from . import recover as recovermod
from . import store as storemod


def _looks_like_feed(resp: "fetchmod.Response") -> bool:
    """True when a response is a feed rather than an HTML page."""
    content_type = (resp.content_type or "").lower()
    if "xml" in content_type and "html" not in content_type:
        return True
    head = resp.html[:2000].lstrip()
    if head.startswith("<?xml") or head.startswith("<rss") or head.startswith("<feed"):
        return True
    return "<rss" in head.lower() or "<feed" in head.lower()


def _is_site_title(title: str, resp: "fetchmod.Response") -> bool:
    """True when a page title is really the site's name, not the article.

    A client-rendered page often sets ``<title>`` to the site name.
    When a recovered source knows the real headline, it is better.
    """
    if not title:
        return False
    site_name = ""
    for prop in ("og:site_name", "application-name"):
        match = re.search(
            r'<meta[^>]+(?:property|name)=["\']' + re.escape(prop)
            + r'["\'][^>]*content=["\'](.*?)["\']',
            resp.html,
            re.S | re.I,
        )
        if match:
            site_name = match.group(1).strip()
            break
    if not site_name:
        # Fall back to the host name.
        match = re.match(r"https?://([^/]+)", resp.final_url or resp.url)
        if match:
            site_name = match.group(1)
    if not site_name:
        return False
    return site_name.lower() in title.lower()


def _looks_generic_title(title: str, resp: "fetchmod.Response") -> bool:
    """True when a title is the site name or a generic placeholder.

    Some client-rendered pages set ``<title>`` to the site name and
    carry no meta tags at all, so there is nothing else to compare
    against. A title equal to the host name is the giveaway.
    """
    if not title:
        return True
    match = re.match(r"https?://([^/]+)", resp.final_url or resp.url)
    if not match:
        return False
    host = match.group(1).lower()
    lowered = title.lower()
    if host in lowered:
        return True
    # "Site Name - Tagline" style: compare the first part to the host.
    site = lowered.split(" - ")[0].split(" | ")[0].split(" \u2014 ")[0].strip()
    return bool(site) and site == host.split(".")[0]


def _connection_error(resp) -> str:
    """Describe a fetch that never reached the server.

    There is no HTTP status 0; saying "http 0" reads like a broken
    server response rather than "could not connect".
    """
    reason = resp.headers.get("error", "") if getattr(resp, "headers", None) else ""
    reason = reason.strip()
    if reason:
        return f"could not fetch {resp.url}: {reason}"
    return f"could not fetch {resp.url}"


def _cmd_read(args: argparse.Namespace) -> int:
    resp = fetchmod.fetch(args.url, timeout=args.timeout)
    if not resp.ok:
        if resp.status == 0:
            print(f"error: {_connection_error(resp)}", file=sys.stderr)
        else:
            print(f"error: http {resp.status} for {resp.url}", file=sys.stderr)
        return 1

    # A PDF is not readable text. Printing it fills the terminal with
    # binary, which looks like a successful read of garbage.
    if resp.is_pdf:
        print(
            "error: this URL returned a PDF, not readable text.\n"
            "  Extract the text from the PDF separately, then read that.",
            file=sys.stderr,
        )
        return 1

    # A feed URL read as a page yields XML noise. Detect and handle it.
    if _looks_like_feed(resp):
        feed = fetchmod.parse_feed(resp.html)
        if feed.items:
            print(f"# {feed.title or resp.final_url or resp.url}\n")
            if feed.description:
                print(f"{feed.description}\n")
            for item in feed.items[: (args.limit or len(feed.items))]:
                stamp = storemod.format_date(storemod.parse_date(item.published))
                if stamp:
                    print(f"- **{item.title}** — {stamp}")
                else:
                    print(f"- **{item.title}**")
                if item.link:
                    print(f"  {item.link}")
                if args.summary and item.summary:
                    snippet = " ".join(
                        storemod.clean_summary(item.summary).split()
                    )[: args.summary]
                    if snippet:
                        print(f"  > {snippet}")
                print()
            return 0

    doc = htmltext.extract(resp.html, url=resp.final_url or resp.url)
    body = _render_body(doc, args.format)

    # JS-rendered pages leave little prose in the HTML; look harder.
    if len(body.strip()) < 200:
        salvaged_title, salvaged = recovermod.recover(
            resp.html, url=resp.final_url or resp.url, fetch_fn=fetchmod.fetch
        )
        if len(salvaged) > len(body.strip()):
            body = salvaged
            # A recovered source knows the real headline. The page's own
            # title is often just the site name when the body is
            # rendered client-side, so prefer what the source says.
            if salvaged_title:
                doc.title = salvaged_title

    if args.title:
        print(f"# {doc.title}\n")
    if args.url_out:
        print(f"Source: {resp.final_url or resp.url}\n")
    if not body.strip():
        # A page that yields nothing is not a successful read. Say so,
        # and say why, instead of printing an empty body and exiting 0.
        print(
            "error: no readable text found.\n"
            "  The page was fetched, but its body is rendered by "
            "JavaScript or is not extractable.\n"
            f"  title: {doc.title}\n"
            f"  url:   {resp.final_url or resp.url}",
            file=sys.stderr,
        )
        return 1
    print(body)
    return 0


def _render_body(doc, fmt: str) -> str:
    """Render a document according to the requested format.

    ``auto`` uses Markdown for prose pages and plain text otherwise.
    """
    if fmt == "text":
        return doc.text()
    if fmt == "markdown":
        return doc.markdown()
    return doc.markdown() if len(doc.text()) > 400 else doc.text()


def _cmd_feed(args: argparse.Namespace) -> int:
    resp = fetchmod.fetch(args.url, timeout=args.timeout, accept="application/rss+xml,application/xml,text/xml;q=0.9,*/*;q=0.8")
    if not resp.ok:
        print(f"error: http {resp.status} for {args.url}", file=sys.stderr)
        return 1
    feed = fetchmod.parse_feed(resp.html)
    if not feed.items:
        print(f"error: no items parsed from {args.url}", file=sys.stderr)
        return 1
    print(f"# {feed.title or args.url}")
    if feed.description:
        print(f"\n{feed.description}\n")
    limit = args.limit or len(feed.items)
    for item in feed.items[: (args.limit or len(feed.items))]:
        stamp = storemod.format_date(storemod.parse_date(item.published))
        if stamp:
            print(f"- **{item.title}** — {stamp}")
        else:
            print(f"- **{item.title}**")
        if item.link:
            print(f"  {item.link}")
        if args.summary and item.summary:
            snippet = " ".join(storemod.clean_summary(item.summary).split())[: args.summary]
            if snippet:
                print(f"  > {snippet}")
        print()
    return 0


def _cmd_test(args: argparse.Namespace) -> int:
    """Report what the extractor made of a URL.

    This runs the same pipeline as ``read`` — including the recovery
    fallbacks — so it diagnoses the thing the reader actually gets. A
    diagnostic that runs a different pipeline is worse than none.
    """
    resp = fetchmod.fetch(args.url, timeout=args.timeout)
    if not resp.ok:
        if resp.status == 0:
            print(f"error: {_connection_error(resp)}", file=sys.stderr)
        else:
            print(f"error: http {resp.status}", file=sys.stderr)
        return 1

    doc = htmltext.extract(resp.html, url=resp.final_url or resp.url)
    body = _render_body(doc, "auto")
    recovered = False
    if len(body.strip()) < 200:
        salvaged_title, salvaged = recovermod.recover(
            resp.html, url=resp.final_url or resp.url, fetch_fn=fetchmod.fetch
        )
        if len(salvaged) > len(body.strip()):
            body = salvaged
            recovered = True
            # A recovered source knows the real headline. The page's own
            # title is often just the site name when the body is
            # rendered client-side, so prefer what the source says.
            if salvaged_title:
                doc.title = salvaged_title

    print(f"url:    {resp.final_url or resp.url}")
    print(f"status: {resp.status}")
    print(f"title:  {doc.title}")
    print(f"chars:  {len(body)}")
    print(f"links:  {len(body.split('](')) - 1}")
    if recovered:
        print("note:   body recovered from JSON-LD or embedded JSON")
    if not body.strip():
        print(
            "note:   no readable text; the body is rendered by JavaScript "
            "or is not extractable"
        )
    print("\n--- markdown (first 1200) ---")
    print(body[:1200])
    return 0


def _cmd_subscribe(args: argparse.Namespace) -> int:
    """Register one or more feed URLs."""
    with storemod.Store(args.db) as store:
        added = 0
        for url in args.urls:
            url = url.strip()
            if not url:
                continue
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            resp = fetchmod.fetch(url, timeout=args.timeout, accept="application/rss+xml,application/xml,*/*;q=0.8")
            title = url
            if resp.ok:
                feed = fetchmod.parse_feed(resp.html)
                if feed.title:
                    title = feed.title
                elif not feed.items:
                    print(f"warning: {url} parsed as no feed", file=sys.stderr)
            store.add_source(url, title)
            added += 1
            print(f"+ {title}  ({url})")
        print(f"\n{added} source(s) subscribed. Database: {store.path}")
    return 0


def _cmd_unsubscribe(args: argparse.Namespace) -> int:
    with storemod.Store(args.db) as store:
        for url in args.urls:
            if store.remove_source(url):
                print(f"- removed {url}")
            else:
                print(f"not subscribed: {url}", file=sys.stderr)
    return 0


def _cmd_sources(args: argparse.Namespace) -> int:
    with storemod.Store(args.db) as store:
        rows = store.list_sources()
        if not rows:
            print("No sources subscribed.")
            return 0
        for row in rows:
            print(f"{row['title'] or '(untitled)'}\n  {row['url']}")
        stats = store.stats()
        print(
            f"\n{stats['sources']} sources, {stats['total']} items, "
            f"{stats['unseen']} unseen, {stats['seen']} read"
        )
    return 0


def _cmd_briefing(args: argparse.Namespace) -> int:
    """Fetch subscribed sources and report what has not been read yet."""
    with storemod.Store(args.db) as store:
        rows = store.list_sources()
        if not rows:
            print("No sources subscribed. Use `mote subscribe <feed-url>` first.")
            return 1
        urls = [row["url"] for row in rows]
        outcome = readermod.run(store, urls, timeout=args.timeout, limit=args.fetch_limit)
        print(
            readermod.format_briefing(
                outcome,
                store,
                summary_chars=args.summary,
                mark_seen=args.mark_seen,
                limit=args.limit,
            )
        )
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    with storemod.Store(args.db) as store:
        items = store.history(limit=args.limit)
        if not items:
            print("Nothing recorded yet.")
            return 0
        for item in items:
            stamp = storemod.format_date(item.published)
            seen = "read" if item.seen_at else "unread"
            title = item.title or "(untitled)"
            print(f"- {title}  [{stamp or 'no date'}]  ({seen})")
            if item.link:
                print(f"  {item.link}")
    return 0


def _cmd_save(args: argparse.Namespace) -> int:
    """Fetch a page and keep it: archive it, and optionally draft a memory."""
    resp = fetchmod.fetch(args.url, timeout=args.timeout)
    if not resp.ok:
        if resp.status == 0:
            print(f"error: {_connection_error(resp)}", file=sys.stderr)
        else:
            print(f"error: http {resp.status} for {resp.url}", file=sys.stderr)
        return 1

    doc = htmltext.extract(resp.html, url=resp.final_url or resp.url)
    body = _render_body(doc, "auto")
    if len(body.strip()) < 200:
        _, salvaged = recovermod.recover(
            resp.html, url=resp.final_url or resp.url, fetch_fn=fetchmod.fetch
        )
        if len(salvaged) > len(body.strip()):
            body = salvaged

    if not body.strip():
        print("error: nothing to save (the page yielded no text)", file=sys.stderr)
        return 1

    saved = notesmod.archive(
        title=doc.title or resp.final_url or resp.url,
        url=resp.final_url or resp.url,
        body=body,
        source=args.source or "",
        published=args.published or "",
        directory=Path(args.archive_dir) if args.archive_dir else None,
    )
    print(f"archived: {saved.path}")
    print(f"  {saved.chars} chars, title: {saved.title}")

    if args.draft:
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
        draft = notesmod.draft_memory(
            title=doc.title or resp.final_url or resp.url,
            url=resp.final_url or resp.url,
            body=body,
            thought=args.thought or "",
            kind=args.kind,
            importance=args.importance,
            tags=tags,
            directory=Path(args.draft_dir) if args.draft_dir else None,
        )
        print(f"draft:    {draft.path}")
        print("  the 'thought' section is blank on purpose — write it yourself, then")
        print("  import it with:  mote import-draft <file>")
    return 0


def _cmd_drafts(args: argparse.Namespace) -> int:
    """List pending memory drafts."""
    directory = Path(args.draft_dir) if args.draft_dir else None
    paths = notesmod.list_drafts(directory)
    if not paths:
        print("No pending drafts.")
        return 0
    if args.json:
        print(notesmod.drafts_as_json(directory))
        return 0
    for path in paths:
        fields = notesmod.read_draft(path)
        thought = fields.get("thought", "")
        status = "written" if thought and not thought.startswith("(write") else "empty"
        print(f"{path.name}")
        print(f"  title: {fields.get('title', '')}")
        print(f"  url:   {fields.get('url', '')}")
        print(f"  kind:  {fields.get('kind', '')}  thought: {status}")
    print(f"\n{len(paths)} pending draft(s).")
    return 0


def _cmd_import_draft(args: argparse.Namespace) -> int:
    """Import a draft into the fw memory database."""
    path = Path(args.path)
    if not path.exists():
        print(f"error: no such file: {path}", file=sys.stderr)
        return 1
    fields = notesmod.read_draft(path)
    thought = fields.get("thought", "").strip()
    if not thought or thought.startswith("(write"):
        print(
            "error: the draft has no written thought yet.\n"
            "  Edit the '## thought' section first, then import it.",
            file=sys.stderr,
        )
        return 1

    title = fields.get("title", path.stem)
    url = fields.get("url", "")
    kind = fields.get("kind", "knowledge")
    importance = fields.get("importance", "3")
    tags = fields.get("tags", "")
    detail = f"{thought}\n\nSource: {url}" if url else thought

    command = [
        "fw", "remember", title,
        "--kind", kind,
        "--summary", thought.splitlines()[0][:200],
        "--detail", detail,
        "--importance", str(importance),
    ]
    if tags:
        command += ["--tags", tags]
    if args.source:
        command += ["--source", args.source]

    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        print("error: the 'fw' command was not found on PATH", file=sys.stderr)
        return 1
    except subprocess.TimeoutExpired:
        print("error: 'fw remember' timed out", file=sys.stderr)
        return 1

    if result.returncode != 0:
        print(f"error: fw remember failed: {result.stderr.strip()}", file=sys.stderr)
        return 1
    print(result.stdout.strip())
    if not args.keep:
        path.unlink()
        print(f"removed draft: {path}")
    return 0


def _cmd_mark_read(args: argparse.Namespace) -> int:
    """Mark feed items as read, so 'what have I actually read' is recorded.

    Without this, the reading record and the thinking record never meet:
    a source looks unjudged forever, and there is no way to tell "read
    but not worth remembering" from "never opened".
    """
    with storemod.Store(args.db) as store:
        rows = store.list_sources()
        urls = [row["url"] for row in rows]
        if args.source:
            urls = [u for u in urls if args.source in u]
        if not urls:
            print("No matching sources.", file=sys.stderr)
            return 1

        marked = 0
        for url in urls:
            count = store.mark_all_seen(url)
            marked += count
            if not args.quiet:
                print(f"- {url}: {count} item(s) marked read")
        if args.quiet:
            print(f"{marked} item(s) marked read")
        else:
            print(f"\n{marked} item(s) marked read.")
    return 0


def _cmd_reason(args: argparse.Namespace) -> int:
    """Show the reasoning behind conclusions, not just the conclusions."""
    from . import reasoning as reasoningmod

    directory = Path(args.reasoning_dir) if args.reasoning_dir else None
    if args.question:
        records = reasoningmod.find(args.question, directory)
    else:
        records = reasoningmod.load(directory)
    if not records:
        print("No reasoning records." if not args.question
              else f"No record matching {args.question!r}.")
        return 1
    print(reasoningmod.render(records))
    return 0


def _cmd_measure(args: argparse.Namespace) -> int:
    """Report measurements, each with the method that produced it."""
    from . import measure as measuremod

    if args.json:
        print(measuremod.report_json(args.agent_db, args.memory_db))
    else:
        print(measuremod.report_text(args.agent_db, args.memory_db))
    return 0


def _cmd_yield(args: argparse.Namespace) -> int:
    """Show which sources actually produced thought, not just volume."""
    from . import shapes as shapesmod
    from . import sources as sourcesmod

    memory_db = args.memory_db or None
    reader_db = args.reader_db
    if reader_db is None:
        default_reader = Path(
            os.environ.get("MOTE_DB")
            or os.path.join(
                os.environ.get("XDG_DATA_HOME")
                or os.path.join(os.path.expanduser("~"), ".local", "share"),
                "mote",
                "reader.db",
            )
        )
        reader_db = str(default_reader)

    report = sourcesmod.build_report(memory_db=memory_db, reader_db=reader_db)
    if not report.total_memories:
        print("No memories found.")
        return 1
    if args.json:
        print(sourcesmod.report_as_json(report))
    else:
        print(sourcesmod.format_report(report))
        if args.shapes:
            print()
            shape_report = shapesmod.build_report(
                memory_db or sourcesmod.default_db_path(),
                include_suggestions=True,
            )
            print(shapesmod.format_report(shape_report))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mote", description="Mote's reading tools")
    parser.add_argument("--timeout", type=int, default=30, help="network timeout in seconds")
    parser.add_argument("--db", default=None, help="path to the item database")
    sub = parser.add_subparsers(dest="command", required=True)

    read = sub.add_parser("read", help="fetch a page and print its readable text")
    read.add_argument("url")
    read.add_argument("--format", choices=["auto", "markdown", "text"], default="auto")
    read.add_argument("--title", action="store_true", help="print the title")
    read.add_argument("--url-out", action="store_true", help="print the source URL")
    read.add_argument(
        "--limit", type=int, default=20, help="max feed items (0 = all)"
    )
    read.add_argument("--summary", type=int, default=0, help="show N chars of summary")
    read.set_defaults(func=_cmd_read)

    feed = sub.add_parser("feed", help="read an RSS/Atom feed")
    feed.add_argument("url")
    feed.add_argument("--limit", type=int, default=20, help="max items to show (0 = all)")
    feed.add_argument("--summary", type=int, default=0, help="show N chars of summary")
    feed.set_defaults(func=_cmd_feed)

    test = sub.add_parser("test", help="diagnose extraction on a URL")
    test.add_argument("url")
    test.set_defaults(func=_cmd_test)

    subscribe = sub.add_parser("subscribe", help="register feed sources")
    subscribe.add_argument("urls", nargs="+", help="feed URLs")
    subscribe.set_defaults(func=_cmd_subscribe)

    unsubscribe = sub.add_parser("unsubscribe", help="remove feed sources")
    unsubscribe.add_argument("urls", nargs="+")
    unsubscribe.set_defaults(func=_cmd_unsubscribe)

    sources = sub.add_parser("sources", help="list subscribed sources")
    sources.set_defaults(func=_cmd_sources)

    briefing = sub.add_parser("briefing", help="fetch sources and show what is unread")
    briefing.add_argument(
        "--limit", type=int, default=0, help="max items to display (0 = all)"
    )
    briefing.add_argument(
        "--fetch-limit", type=int, default=50, help="max items to fetch per source"
    )
    briefing.add_argument("--summary", type=int, default=0, help="show N chars of summary")
    briefing.add_argument("--mark-seen", action="store_true", help="mark shown items as read")
    briefing.set_defaults(func=_cmd_briefing)

    history = sub.add_parser("history", help="show recently recorded items")
    history.add_argument("--limit", type=int, default=20)
    history.set_defaults(func=_cmd_history)

    save = sub.add_parser("save", help="fetch a page and keep it (archive + draft)")
    save.add_argument("url")
    save.add_argument("--draft", action="store_true", help="also create a memory draft")
    save.add_argument("--thought", default="", help="what mattered about it, in your words")
    save.add_argument("--kind", default="knowledge", help="memory kind for the draft")
    save.add_argument("--importance", type=int, default=3, help="importance 0-5")
    save.add_argument("--tags", default="", help="comma-separated tags")
    save.add_argument("--source", default="", help="free-text source label")
    save.add_argument("--published", default="", help="publication date, if known")
    save.add_argument("--archive-dir", default=None)
    save.add_argument("--draft-dir", default=None)
    save.set_defaults(func=_cmd_save)

    drafts = sub.add_parser("drafts", help="list pending memory drafts")
    drafts.add_argument("--json", action="store_true", help="output JSON")
    drafts.add_argument("--draft-dir", default=None)
    drafts.set_defaults(func=_cmd_drafts)

    importer = sub.add_parser("import-draft", help="save a written draft into memory")
    importer.add_argument("path")
    importer.add_argument("--source", default="", help="memory source label")
    importer.add_argument("--keep", action="store_true", help="keep the draft file")
    importer.set_defaults(func=_cmd_import_draft)

    yield_cmd = sub.add_parser(
        "yield", help="which sources produced thought, not just volume"
    )
    yield_cmd.add_argument("--memory-db", default=None, help="path to the memory database")
    yield_cmd.add_argument("--reader-db", default=None, help="path to the reader database")
    yield_cmd.add_argument("--json", action="store_true", help="output JSON")
    yield_cmd.add_argument(
        "--shapes", action="store_true",
        help="also report the mix of content shapes behind the reflections",
    )
    yield_cmd.set_defaults(func=_cmd_yield)

    mark = sub.add_parser(
        "mark-read", help="mark feed items as read (records what was actually read)"
    )
    mark.add_argument("--source", default="", help="only this feed URL substring")
    mark.add_argument("--quiet", action="store_true")
    mark.set_defaults(func=_cmd_mark_read)

    measure_cmd = sub.add_parser(
        "measure", help="measurements, each stated with the method that produced it"
    )
    measure_cmd.add_argument("--agent-db", default=None, help="transcript database")
    measure_cmd.add_argument("--memory-db", default=None, help="memory database")
    measure_cmd.add_argument("--json", action="store_true", help="output JSON")
    measure_cmd.set_defaults(func=_cmd_measure)

    reason = sub.add_parser(
        "reason", help="the reasoning behind conclusions, not just the conclusions"
    )
    reason.add_argument("question", nargs="?", default="", help="search fragment")
    reason.add_argument("--reasoning-dir", default=None)
    reason.set_defaults(func=_cmd_reason)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
