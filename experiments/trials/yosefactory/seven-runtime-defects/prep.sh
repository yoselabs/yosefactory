#!/bin/bash
# usage: prep.sh <dest> [--at solution]
# Creates <dest> as a fresh one-commit git repository holding the base tree
# (or the solution tree with --at solution) and a ready .venv inside it.
set -Eeuo pipefail
BASE=4ed617decf1e0aab1827fde489a7fc1c811b909f
SOLUTION=4d5d04f315c83f54fbf7130b9f1a78e81f1d0629
SRC=${YOSEFACTORY_SRC:-/tmp/w/mine-yosefactory}
export PATH=/tmp/bin:$PATH
dest=${1:?usage: prep.sh <dest> [--at solution]}
rev=$BASE
if [ "${2:-}" = "--at" ]; then
  [ "${3:-}" = "solution" ] || { echo "unknown --at ${3:-}" >&2; exit 2; }
  rev=$SOLUTION
fi
if [ -e "$dest" ] && [ -n "$(ls -A "$dest" 2>/dev/null)" ]; then echo "dest not empty: $dest" >&2; exit 2; fi
mkdir -p "$dest"
dest=$(cd "$dest" && pwd)
err=$(mktemp /tmp/prep-err-XXXXXXXX)
trap 'code=$?; cat "$err" >&2; rm -f "$err"; exit $code' ERR
exec 3>&1 >/dev/null 2>"$err"
git -C "$SRC" archive "$rev" | tar -x --no-same-owner -C "$dest"
cd "$dest"
git init -q -b main .
git add -A
GIT_AUTHOR_DATE=2026-01-01T00:00:00Z GIT_COMMITTER_DATE=2026-01-01T00:00:00Z \
  git -c user.name=trial -c user.email=trial@example.invalid -c commit.gpgsign=false \
  commit -q --no-verify -m "base"
# environment per dest (a venv cannot be copied between directories); uv's shared cache makes this cheap
env -u VIRTUAL_ENV -u UV_PROJECT_ENVIRONMENT uv sync --frozen -q
# leave the tree clean: the venv must be ignored
if [ -n "$(git status --porcelain)" ]; then echo ".venv/" >> .git/info/exclude; fi
[ -z "$(git status --porcelain)" ]
[ "$(git rev-list --all --count)" = 1 ]
rm -f "$err"
echo ready >&3
