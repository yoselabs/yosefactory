#!/bin/bash
# usage: prep.sh <dest> [--at solution]
# Creates <dest> as a fresh one-commit git repository holding the base tree
# (or the solution tree with --at solution) and a ready .venv inside it. Prints only "ready".
set -Eeuo pipefail
BASE=133b544b1aa5a4a609abfe1f0426bd170d21f8f6
SOLUTION=4ed617decf1e0aab1827fde489a7fc1c811b909f
ENVMODE=solution   # own: uv sync --frozen with the tree's own lock; solution: the SOLUTION commit's locked package set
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
if [ "$ENVMODE" = own ]; then
  env -u VIRTUAL_ENV -u UV_PROJECT_ENVIRONMENT uv sync --frozen -q
else
  # The solution commit changes pyproject.toml and uv.lock together with the code. The tree stays exactly
  # as archived; only the venv gets the solution commit's locked packages, so the check measures the code.
  lockdir=$(mktemp -d /tmp/prep-lock-XXXXXXXX)
  git -C "$SRC" show "$SOLUTION:pyproject.toml" > "$lockdir/pyproject.toml"
  git -C "$SRC" show "$SOLUTION:uv.lock" > "$lockdir/uv.lock"
  ( cd "$lockdir" && env -u VIRTUAL_ENV -u UV_PROJECT_ENVIRONMENT uv export --frozen --no-emit-project --no-hashes -q -o "$lockdir/req.txt" )
  env -u VIRTUAL_ENV uv venv -q --python 3.12 "$dest/.venv"
  uv pip install -q --python "$dest/.venv/bin/python" -r "$lockdir/req.txt"
  uv pip install -q --python "$dest/.venv/bin/python" --no-deps -e "$dest"
  rm -rf "$lockdir"
fi
# leave the tree clean: the venv must be ignored
if [ -n "$(git status --porcelain)" ]; then echo ".venv/" >> .git/info/exclude; fi
[ -z "$(git status --porcelain)" ]
[ "$(git rev-list --all --count)" = 1 ]
rm -f "$err"
echo ready >&3
