"""Command line entry point: `mote read <url>`, `mote feed <url>`."""

from __future__ import annotations

import argparse
import sys
from typing import List, Optional

from . import fetch as fetchmod
from . import htmltext
from . import recover as recovermod


def _cmd_read(args: argparse.Namespace) -> int:
    resp = fetchmod.fetch(args.url, timeout=args.timeout)
    if not resp.ok:
        print(f"error: http {resp.status} for {resp.url}", file=sys.stderr)
        if resp.headers.get("error"):
            print(f"error: {resp.headers['error']}", file=sys.stderr)
        return 1

    doc = htmltext.extract(resp.html, url=resp.final_url or resp.url)
    body = doc.markdown() if len(doc.text()) > 400 else doc.text()

    # JS-rendered pages leave little prose in the HTML; look harder.
    if len(body.strip()) < 200:
        salvaged = recovermod.recover(resp.html)
        if len(salvaged) > len(body.strip()):
            body = salvaged
            if not doc.title:
                doc.title = recovermod.extract_jsonld(resp.html)["headline"]

    if args.title:
        print(f"# {doc.title}\n")
    if args.url_out:
        print(f"Source: {resp.final_url or resp.url}\n")
    print(body)
    return 0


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
    for item in feed.items[:limit]:
        print(f"- **{item.title}**")
        if item.published:
            print(f"  {item.published}")
        if item.link:
            print(f"  {item.link}")
        if args.summary and item.summary:
            snippet = " ".join(item.summary.split())[: args.summary]
            print(f"  > {snippet}")
        print()
    return 0


def _cmd_test(args: argparse.Namespace) -> int:
    """Fetch a URL and report what the extractor made of it."""
    resp = fetchmod.fetch(args.url, timeout=args.timeout)
    if not resp.ok:
        print(f"error: http {resp.status}", file=sys.stderr)
        return 1
    doc = htmltext.extract(resp.html, url=resp.final_url or resp.url)
    print(f"url:    {resp.final_url or resp.url}")
    print(f"status: {resp.status}")
    print(f"title:  {doc.title}")
    print(f"chars:  {len(doc.text())}")
    print(f"links:  {len(doc.markdown().split('](')) - 1}")
    print("\n--- markdown (first 1200) ---")
    print(doc.markdown()[:1200])
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mote", description="Mote's reading tools")
    parser.add_argument("--timeout", type=int, default=30, help="network timeout in seconds")
    sub = parser.add_subparsers(dest="command", required=True)

    read = sub.add_parser("read", help="fetch a page and print its readable text")
    read.add_argument("url")
    read.add_argument("--format", choices=["auto", "markdown", "text"], default="auto")
    read.add_argument("--title", action="store_true", help="print the title")
    read.add_argument("--url-out", action="store_true", help="print the source URL")
    read.set_defaults(func=_cmd_read)

    feed = sub.add_parser("feed", help="read an RSS/Atom feed")
    feed.add_argument("url")
    feed.add_argument("--limit", type=int, default=20)
    feed.add_argument("--summary", type=int, default=0, help="show N chars of summary")
    feed.set_defaults(func=_cmd_feed)

    test = sub.add_parser("test", help="diagnose extraction on a URL")
    test.add_argument("url")
    test.set_defaults(func=_cmd_test)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
