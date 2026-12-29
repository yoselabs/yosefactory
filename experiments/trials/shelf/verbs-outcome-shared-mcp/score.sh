#!/bin/bash
# usage: score.sh <dest>   -> one json line; exit 0 when it ran
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HIDDEN="${HIDDEN_DIR:-$HERE/../../../corpus/shelf/verbs-outcome-shared-mcp/hidden}"
PY="${SHELF_PY:-${SHELF_VENV:-/tmp/w/venv-shelf}/bin/python}"
dest="$(cd "$1" && pwd)" || { echo '{"pass":false,"passed":0,"failed":0,"errors":1,"seconds":0,"tail":"no dest"}'; exit 0; }
[ -d "$HIDDEN" ] || { echo '{"pass":false,"passed":0,"failed":0,"errors":1,"seconds":0,"tail":"hidden dir missing"}'; exit 0; }
cp -r "$HIDDEN/." "$dest/"
bt="$(mktemp -d)"; out="$bt/out.txt"
cd "$dest"
start=$(date +%s.%N)
unset PYTEST_ADDOPTS PYTEST_PLUGINS
env PYTHONPATH="$PWD/packages/verbs/src:$(ls -d "$PWD"/packages/*/src | paste -sd:)" PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0 TZ=UTC timeout 300 "$PY" -m pytest -c /dev/null --rootdir packages/verbs --confcutdir packages/verbs -p no:cacheprovider -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function -q --basetemp "$bt/b" packages/verbs/tests/test_declared_cli_shapes.py packages/verbs/tests/test_shared_params.py packages/verbs/tests/test_verdict_reply.py >"$out" 2>&1
code=$?
end=$(date +%s.%N)
"$PY" -I - "$out" "$code" "$start" "$end" <<'PY'
import json, re, sys
text = open(sys.argv[1], errors="replace").read()
code = int(sys.argv[2]); secs = round(float(sys.argv[4]) - float(sys.argv[3]), 2)
last = ""
for line in reversed(text.strip().splitlines()):
    if re.search(r"\b(passed|failed|errors?|no tests ran)\b", line) and " in " in line:
        last = line; break
def n(word):
    m = re.search(r"(\d+) " + word, last)
    return int(m.group(1)) if m else 0
tail = text[-300:]
if code == 124:
    tail = "TIMEOUT after 300 s; " + tail[-270:]
print(json.dumps({"pass": code == 0 and n("passed") > 0 and n("failed") == 0 and n("errors?") == 0, "passed": n("passed"), "failed": n("failed"), "errors": n("errors?"), "seconds": secs, "tail": tail}))
PY
rm -rf "$bt"
exit 0
