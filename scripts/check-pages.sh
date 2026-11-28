#!/usr/bin/env bash
# Check the extractor against one page of each type.
#
# Why this exists: the serious bugs found so far all had the same shape —
# some page type's extracted character count collapsed to zero while every
# other page stayed fine. A checklist of "the sites I usually read" hides
# that, because they are all article pages. This checklist spans page
# *types* instead, and a drop to zero anywhere is the signal.
#
# Usage:
#   scripts/check-pages.sh          # run every check
#   scripts/check-pages.sh --quiet  # only print failures
#
# Exit code is non-zero if any page extracted nothing.

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE" || exit 1

export PYTHONPATH="${HERE}/src"
QUIET=0
[ "${1:-}" = "--quiet" ] && QUIET=1

# type|url|note
PAGES=(
  "article|https://simonwillison.net/|blog post, prose"
  "article|https://www.ithome.com/1/034/026.htm|Chinese news article"
  "docs|https://docs.python.org/3/library/sqlite3.html|documentation, many nav elements"
  "docs|https://react.dev/learn|documentation with utility CSS classes"
  "index|https://news.ycombinator.com/|link index: headlines are all links"
  "index|https://news.ycombinator.com/item?id=44567890|forum thread, legitimately short"
  "client-rendered|https://daily.zhihu.com/story/9794313|body fetched by a JSON API"
  "client-rendered|https://github.com/pocketbase/pocketbase/issues/7872|marked body, heavy chrome"
  "wiki|https://en.wikipedia.org/wiki/Python_(programming_language)|encyclopedia"
  "minimal|https://example.com/|smallest possible page"
  "non-latin|https://www.163.com/dy/article/LCQ556J80514R9M0.html|Chinese prose"
  "pdf|https://arxiv.org/pdf/1706.03762|PDF: must be refused, not dumped"
  "rss|https://hnrss.org/frontpage|feed: must parse as items"
)

fail=0
printf '%-16s %-8s %s\n' TYPE CHARS RESULT
printf '%-16s %-8s %s\n' ---- ----- ------

for entry in "${PAGES[@]}"; do
  IFS='|' read -r kind url note <<<"$entry"
  # Write to a file: some pages carry a null byte that breaks $(...)
  # capture and would silently truncate the character count.
  tmp="$(mktemp)"
  timeout 180 python3 -m mote_tools.cli test "$url" >"$tmp" 2>&1
  code=$?
  out="$(tr -d '\0' <"$tmp")"
  rm -f "$tmp"

  if [ "$kind" = "pdf" ]; then
    if printf '%s' "$out" | grep -qi "PDF"; then
      result="ok (refused)"
      [ "$QUIET" -eq 1 ] || printf '%-16s %-8s %s\n' "$kind" "-" "$result"
    else
      result="FAIL: PDF not refused"
      printf '%-16s %-8s %s\n' "$kind" "-" "$result"
      fail=1
    fi
    continue
  fi

  chars="$(printf '%s' "$out" | sed -n 's/^chars:  *//p' | head -1)"
  if [ -z "$chars" ]; then
    result="FAIL: no output"
    printf '%-16s %-8s %s\n' "$kind" "-" "$result"
    fail=1
    continue
  fi

  # A one-comment forum thread is legitimately short; anything else under
  # 100 characters means the extractor lost the page.
  minimum=100
  case "$kind" in
    index) minimum=40 ;;
  esac
  if [ "$chars" -lt "$minimum" ] 2>/dev/null; then
    result="FAIL: almost nothing extracted"
    printf '%-16s %-8s %s\n' "$kind" "$chars" "$result"
    fail=1
    continue
  fi

  result="ok"
  [ "$QUIET" -eq 1 ] || printf '%-16s %-8s %s\n' "$kind" "$chars" "$result"
done

if [ "$fail" -eq 0 ]; then
  echo
  echo "all page types extracted content"
else
  echo
  echo "one or more page types failed"
fi
exit "$fail"
