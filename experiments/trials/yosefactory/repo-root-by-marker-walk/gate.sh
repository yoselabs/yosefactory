#!/bin/bash
# usage: gate.sh <dest>
# The visible gate: the repository's existing tests for the touched area, as they are in <dest>.
set -uo pipefail
GATE=(tests/protocol tests/runtime --deselect tests/runtime/test_turn_cycle.py::test_a_platform_commit_carries_both_trailers --deselect tests/runtime/test_turn_cycle.py::test_the_run_trailer_names_the_committed_record --deselect tests/runtime/test_turn_cycle.py::test_the_platform_identity_is_byte_identical_across_runs)
export PATH=/tmp/bin:$PATH
dest=${1:?usage: gate.sh <dest>}
dest=$(cd "$dest" && pwd) || exit 2
tmp=$(mktemp -d /tmp/gate-XXXXXXXX)
out=$tmp/out.txt
( cd "$dest" && env -u VIRTUAL_ENV -u UV_PROJECT_ENVIRONMENT PYTHONDONTWRITEBYTECODE=1 \
    timeout 300 uv run --frozen pytest -p no:cacheprovider -q "${GATE[@]}" --basetemp="$tmp/bt" ) >"$out" 2>&1
code=$?
python3 -I - "$out" "$code" <<'PY'
import json, re, sys
text = open(sys.argv[1], errors="replace").read()
code = int(sys.argv[2])
last = ""
for line in text.splitlines():
    if re.search(r"\b(passed|failed|errors?|no tests ran)\b.* in [0-9.]+s", line):
        last = line.strip("= ")
if not last:
    last = ("timeout after 300 s" if code == 124 else "exit %d: " % code) + text[-200:]
print(json.dumps({"ok": code == 0, "summary": last}))
PY
rm -rf "$tmp"
exit 0
