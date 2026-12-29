#!/usr/bin/env bash
# prep.sh <dest> [--at solution]  ->  fresh one-commit git repo holding the base (or solution) tree. Prints "ready".

set -u
SLUG="any-gate-python-subfolder-tests-and-audits"
PKG="any-gate-python"
BASE="0c601161a8aef9cdfc56465b9c5f17bb1903abcd"
SOLUTION="a5a0bae0033c67f2f4a9665f6b33fe5e93fc7bbb"
PYPATH_REL="packages/any-gate-python/src packages/content-digest/src packages/stream-proc/src packages/async-scope/src packages/any-gate/src packages/atomic-io/src packages/child-env/src"          # package sources the check needs, relative to the repo root
CHECK_FILES="packages/any-gate-python/tests/test_python_selection.py packages/any-gate-python/tests/test_reads_audit.py"
PYTEST_FLAGS="-c /dev/null --rootdir packages/$PKG --confcutdir packages/$PKG -p no:cacheprovider -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function -q"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SHELF_REPO="${SHELF_REPO:-/tmp/w/mine-shelf}"      # a clone of yoselabs/shelf that has both commits (read only)
SHELF_VENV="${SHELF_VENV:-/tmp/w/venv-shelf}"      # shared venv, never written to by a trial
pypath() { local d="$1" out="" p; for p in $PYPATH_REL; do out="${out:+$out:}$d/$p"; done; printf %s "$out"; }
clean_env() {
  unset PYTEST_ADDOPTS PYTEST_PLUGINS PYTHONSTARTUP PYTHONHOME VIRTUAL_ENV
  export PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 LC_ALL=C.UTF-8 TZ=UTC
}

dest="${1:?usage: prep.sh <dest> [--at solution]}"; rev="$BASE"
if [ "${2:-}" = "--at" ]; then [ "${3:-}" = "solution" ] || { echo "only '--at solution' is supported" >&2; exit 2; }; rev="$SOLUTION"; fi
[ -e "$dest" ] && [ -n "$(ls -A "$dest" 2>/dev/null)" ] && { echo "dest exists and is not empty: $dest" >&2; exit 2; }
git -C "$SHELF_REPO" cat-file -e "$rev^{commit}" 2>/dev/null || { echo "commit $rev not in $SHELF_REPO (set SHELF_REPO)" >&2; exit 3; }
mkdir -p "$dest" && dest="$(cd "$dest" && pwd)"
# the shared venv is never built or changed here
[ -x "$SHELF_VENV/bin/python" ] || { echo "no interpreter at $SHELF_VENV/bin/python (set SHELF_VENV)" >&2; exit 4; }
"$SHELF_VENV/bin/python" -c 'import pytest' 2>/dev/null || { echo "venv $SHELF_VENV has no pytest" >&2; exit 4; }
git -C "$SHELF_REPO" archive "$rev" | tar -x -C "$dest" || exit 5
(
  cd "$dest" || exit 5
  export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
  export GIT_AUTHOR_NAME=trial GIT_AUTHOR_EMAIL=trial@example.invalid GIT_COMMITTER_NAME=trial GIT_COMMITTER_EMAIL=trial@example.invalid
  export GIT_AUTHOR_DATE="2000-01-01T00:00:00Z" GIT_COMMITTER_DATE="2000-01-01T00:00:00Z"
  git init -q -b main . && git add -A -f . && git commit -q -m "start" || exit 5
  want="$(git -C "$SHELF_REPO" rev-parse "$rev^{tree}")"; got="$(git rev-parse 'HEAD^{tree}')"
  [ "$want" = "$got" ] || { echo "tree mismatch: want $want got $got" >&2; exit 6; }
  # local identity so a solver can commit; the venv link is kept out of `git status`
  git config user.name trial && git config user.email trial@example.invalid
  printf '.venv\n__pycache__/\n' >> .git/info/exclude
  ln -s "$SHELF_VENV" .venv
) >&2 || exit $?
echo ready
