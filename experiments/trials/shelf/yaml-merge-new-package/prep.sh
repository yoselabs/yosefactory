#!/usr/bin/env bash
# prep.sh <dest> [--at solution]  ->  fresh one-commit git repo holding the base (or solution) tree. Prints "ready".

set -u
SLUG="yaml-merge-new-package"
PKG="yaml-merge"
BASE="941ee5b7386e938525b377f34d9a0fab9de45330"
SOLUTION="248d794629f888137df504fa3ed3aec84da123c6"
PYPATH_REL="packages/yaml-merge/src"          # package sources the check needs, relative to the repo root
CHECK_FILES="packages/yaml-merge/tests/test_boundary_yaml_merge.py packages/yaml-merge/tests/test_yaml_merge.py"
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
# shared venv: reuse, or build once under a lock (pinned to the versions the case was validated with)
if [ ! -x "$SHELF_VENV/bin/python" ]; then
  mkdir -p "$(dirname "$SHELF_VENV")"
  ( flock 9
    if [ ! -x "$SHELF_VENV/bin/python" ]; then
      uv venv -q --python 3.13 "$SHELF_VENV.tmp.$$" >&2 &&
      uv pip install -q --python "$SHELF_VENV.tmp.$$/bin/python" pytest==9.2.0 pytest-asyncio==1.5.0 pytest-bdd==9.0.1 hypothesis==6.179.0 \
        pydantic==2.14.4 markdown-it-py==4.4.0 mdit-py-plugins==0.8.0 curl_cffi==0.17.1 ruamel.yaml==0.19.1 pyyaml httpx >&2 &&
      mv "$SHELF_VENV.tmp.$$" "$SHELF_VENV"
    fi ) 9>"$SHELF_VENV.lock" || { echo "could not build venv $SHELF_VENV" >&2; exit 4; }
fi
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
