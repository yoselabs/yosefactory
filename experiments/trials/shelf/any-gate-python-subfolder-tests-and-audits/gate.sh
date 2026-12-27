#!/usr/bin/env bash
# gate.sh <dest>  ->  one json line. The package's own test suite as it stands in dest.

set -u
SLUG="any-gate-python-subfolder-tests-and-audits"
PKG="any-gate-python"
BASE="0c601161a8aef9cdfc56465b9c5f17bb1903abcd"
SOLUTION="a5a0bae0033c67f2f4a9665f6b33fe5e93fc7bbb"
PYPATH_REL="packages/any-gate-python/src packages/content-digest/src packages/stream-proc/src packages/async-scope/src packages/any-gate/src packages/atomic-io/src packages/child-env/src"          # package sources the check needs, relative to the repo root
CHECK_FILES="packages/any-gate-python/tests/test_python_selection.py packages/any-gate-python/tests/test_reads_audit.py"
PYTEST_FLAGS="-c /dev/null --rootdir packages/$PKG --confcutdir packages/$PKG -p no:cacheprovider -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function -q"
# needs pytest-xdist, which the shared venv does not have; it is unrelated to the ticket
GATE_DESELECT="--deselect tests/test_pytest_stages.py::test_workers_run_the_parallel_stage_across_processes"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SHELF_REPO="${SHELF_REPO:-/tmp/w/mine-shelf}"      # a clone of yoselabs/shelf that has both commits (read only)
SHELF_VENV="${SHELF_VENV:-/tmp/w/venv-shelf}"      # shared venv, never written to by a trial
pypath() { local d="$1" out="" p; for p in $PYPATH_REL; do out="${out:+$out:}$d/$p"; done; printf %s "$out"; }
clean_env() {
  unset PYTEST_ADDOPTS PYTEST_PLUGINS PYTHONSTARTUP PYTHONHOME VIRTUAL_ENV
  export PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 LC_ALL=C.UTF-8 TZ=UTC
}

emit() { # emit <kind> <exit> <seconds> <logfile>
  "$dest/.venv/bin/python" -I -S - "$@" <<'PY'
import json, re, sys
kind, rc, secs, log = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), sys.argv[4]
text = open(log, encoding="utf-8", errors="replace").read()
text = re.sub(r"\x1b\[[0-9;]*m", "", text)
lines = [l for l in text.strip().splitlines() if l.strip()]
summary = ""
for l in reversed(lines):
    if re.search(r"\b(passed|failed|errors?|no tests ran)\b.* in [0-9.]+s", l):
        summary = l.strip(" ="); break
def n(word):
    m = re.search(r"(\d+) " + word, summary); return int(m.group(1)) if m else 0
passed, failed, errors = n("passed"), n("failed"), n("errors?")
if kind == "score":
    if rc == 124: summary = "timeout after 300 s"
    out = {"pass": rc == 0 and passed > 0 and failed == 0 and errors == 0, "passed": passed, "failed": failed,
           "errors": errors, "seconds": secs, "tail": text.strip()[-300:]}
else:
    if rc == 124: summary = "timeout after 300 s"
    out = {"ok": rc == 0, "summary": summary or (lines[-1][-200:] if lines else "no output (exit %d)" % rc)}
print(json.dumps(out))
PY
}

dest="$(cd "${1:?usage: gate.sh <dest>}" && pwd)" || exit 2
[ -x "$dest/.venv/bin/python" ] || { echo '{"ok":false,"summary":"no .venv in dest (run prep.sh)"}'; exit 0; }
if [ -z "$(find "$dest/packages/$PKG/tests" -name 'test_*.py' 2>/dev/null | head -1)" ]; then
  echo "{\"ok\":true,\"summary\":\"no tests in packages/$PKG/tests yet\"}"; exit 0
fi
bt="$(mktemp -d)"; log="$(mktemp)"; trap 'rm -rf "$bt" "$log"' EXIT
clean_env
cd "$dest"
PATH="$dest/.venv/bin:$PATH" PYTHONPATH="$(pypath "$dest")" timeout 300 python -m pytest $PYTEST_FLAGS --basetemp="$bt/b" $GATE_DESELECT "packages/$PKG/tests" >"$log" 2>&1 </dev/null
emit gate "$?" 0 "$log"
exit 0
