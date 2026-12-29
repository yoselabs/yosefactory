#!/bin/bash
# usage: prep.sh <dest> [--at solution]   -> fresh one-commit git repo with the base (or solution) tree; prints "ready"
set -eu
BASE=8c69826279656d41034604fe3ccf97b546135f43
SOLUTION=8bc0850c3385226d0ef2f6a71f94373ad845a305
REPO="${SHELF_REPO:-/tmp/w/mine-shelf}"
PY="${SHELF_PY:-${SHELF_VENV:-/tmp/w/venv-shelf}/bin/python}"
dest="$1"; rev=$BASE
if [ "${2:-}" = "--at" ] && [ "${3:-}" = "solution" ]; then rev=$SOLUTION; fi
[ -e "$dest" ] && [ -n "$(ls -A "$dest" 2>/dev/null)" ] && { echo "dest exists and is not empty: $dest" >&2; exit 1; }
git -C "$REPO" cat-file -e "$rev^{commit}" 2>/dev/null || { echo "commit $rev not in $REPO (set SHELF_REPO to a clone of yoselabs/shelf)" >&2; exit 1; }
[ -x "$PY" ] || { echo "no interpreter at $PY (set SHELF_PY; needs: pytest pytest-asyncio pytest-bdd hypothesis)" >&2; exit 1; }
mkdir -p "$dest"
git -C "$REPO" archive "$rev" | tar -x -C "$dest"
cd "$dest"
git init -q -b main . >/dev/null
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_AUTHOR_DATE="2026-01-01T00:00:00Z" GIT_COMMITTER_DATE="2026-01-01T00:00:00Z"
git add -A >/dev/null
git -c user.name=trial -c user.email=trial@example.invalid -c commit.gpgsign=false -c core.hooksPath=/dev/null commit -q --no-verify -m "base" >/dev/null
[ "$(git rev-parse HEAD^{tree})" = "$(git -C "$REPO" rev-parse "$rev^{tree}")" ] || { echo "tree mismatch" >&2; exit 1; }
ln -s "$(dirname "$(dirname "$PY")")" .venv && echo .venv >> .git/info/exclude
echo ready
