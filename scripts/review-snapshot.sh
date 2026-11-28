#!/usr/bin/env bash
# Prepare a fixed snapshot of mote-tools for an outside reviewer.
#
# A reviewer must test one known state of the code. If the working tree
# changes while they are testing, their findings describe a moving target:
# a command that behaved differently on two runs looks like flakiness when
# it is really "the code changed between runs".
#
# Usage:
#   review-snapshot.sh [destination]
#
# Prints the path to the snapshot on success.

set -euo pipefail

SOURCE="${MOTE_TOOLS_SRC:-/srv/freewill/agent/projects/mote-tools}"
DEST="${1:-/tmp/mote-tools-review}"

if ! command -v git >/dev/null 2>&1; then
  echo "error: git is required" >&2
  exit 1
fi

if [ ! -d "$SOURCE/.git" ]; then
  echo "error: $SOURCE is not a git repository" >&2
  exit 1
fi

REVISION="$(git -C "$SOURCE" rev-parse HEAD)"

rm -rf "$DEST"
mkdir -p "$DEST"

# Export the committed tree only: no uncommitted work, no .git directory.
git -C "$SOURCE" archive "$REVISION" | tar -x -C "$DEST"

cat > "$DEST/.review-snapshot" <<EOF
revision: $REVISION
created:  $(date -Is)
source:   $SOURCE
EOF

cat <<EOF
Review snapshot ready.

  path:     $DEST
  revision: $REVISION

The snapshot is a plain export of that commit. Nothing in it will change
while the reviewer works, so repeated runs of the same command must
produce the same result.

Give the reviewer the path and the revision. If a command behaves
differently across runs, that is a real defect, not a moving target.
EOF

echo "$DEST"
