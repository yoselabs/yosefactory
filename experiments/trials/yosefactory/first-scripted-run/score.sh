#!/bin/bash
# usage: score.sh <dest>
# Copies the hidden files over <dest>, runs the check, prints one json line. Exit 0 when it ran.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
HIDDEN=${HIDDEN_DIR:-$HERE/../../../corpus/yosefactory/first-scripted-run/hidden}
TESTS=(tests/test_first_run.py tests/test_slots.py)
PROBE="any_fence, sqlite_journal, any_workflow, verbs"
dest=${1:?usage: score.sh <dest>}
dest=$(cd "$dest" && pwd) || exit 2
[ -d "$HIDDEN" ] || { echo "hidden dir missing: $HIDDEN" >&2; exit 2; }
cp -R "$HIDDEN/." "$dest/"
tmp=$(mktemp -d /tmp/score-XXXXXXXX)
out=$tmp/out.txt
start=$(date +%s.%N)
if ! ( cd "$dest" && .venv/bin/python -c "import $PROBE" ) >"$out" 2>&1; then
  echo "ENVIRONMENT BROKEN: $dest/.venv is missing or lost packages ($PROBE); this is not a verdict on the solution" >>"$out"
  code=97
else
  ( cd "$dest" && env -u UV_PROJECT_ENVIRONMENT VIRTUAL_ENV="$dest/.venv" PATH="$dest/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 \
      timeout 300 .venv/bin/python -m pytest -p no:cacheprovider "${TESTS[@]}" --basetemp="$tmp/bt" ) >"$out" 2>&1
  code=$?
fi
end=$(date +%s.%N)
python3 -I - "$out" "$code" "$start" "$end" <<'PY'
import json, re, sys
text = open(sys.argv[1], errors="replace").read()
code = int(sys.argv[2]); secs = round(float(sys.argv[4]) - float(sys.argv[3]), 2)
last = ""
for line in text.splitlines():
    if re.search(r"\b(passed|failed|errors?|no tests ran)\b.* in [0-9.]+s", line):
        last = line
def n(word):
    m = re.search(r"(\d+) " + word, last)
    return int(m.group(1)) if m else 0
passed, failed, errors = n("passed"), n("failed"), n("errors?")
if code != 0 and failed == 0 and errors == 0:
    errors = 1  # timeout (124), broken environment (97), crash: nothing countable was reported
ok = code == 0 and passed > 0 and failed == 0 and errors == 0
print(json.dumps({"pass": ok, "passed": passed, "failed": failed, "errors": errors,
                  "seconds": secs, "tail": text[-300:]}))
PY
rm -rf "$tmp"
exit 0
