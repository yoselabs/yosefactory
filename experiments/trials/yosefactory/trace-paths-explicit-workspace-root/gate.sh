#!/bin/bash
# usage: gate.sh <dest>
# The visible gate: the repository's existing tests for the touched area, as they are in <dest>.
set -uo pipefail
GATE=(tests/executor tests/board --deselect tests/executor/test_trace.py::test_a_path_inside_the_workspace_mount_prints_repo_relative)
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
