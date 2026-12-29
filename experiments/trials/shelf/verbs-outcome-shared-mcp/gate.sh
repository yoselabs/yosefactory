#!/bin/bash
# usage: gate.sh <dest>   -> the visible gate: the package's own tests as they are in dest
# one visible test is deselected: it starts `python -I -c "import verbs"`, which needs verbs installed in the venv (this harness uses PYTHONPATH)
set -u
PY="${SHELF_PY:-${SHELF_VENV:-/tmp/w/venv-shelf}/bin/python}"
dest="$(cd "$1" && pwd)" || { echo '{"ok":false,"summary":"no dest"}'; exit 0; }
bt="$(mktemp -d)"; out="$bt/out.txt"
cd "$dest"
unset PYTEST_ADDOPTS PYTEST_PLUGINS
env PYTHONPATH="$PWD/packages/verbs/src:$(ls -d "$PWD"/packages/*/src | paste -sd:)" PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0 TZ=UTC timeout 300 "$PY" -m pytest -c /dev/null --rootdir packages/verbs --confcutdir packages/verbs -p no:cacheprovider -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function -q --basetemp "$bt/b" --deselect tests/test_declare.py::test_importing_verbs_pulls_in_neither_fastmcp_nor_starlette packages/verbs/tests >"$out" 2>&1
code=$?
"$PY" -I - "$out" "$code" <<'PY'
import json, sys
text = open(sys.argv[1], errors="replace").read().strip()
code = int(sys.argv[2])
summary = text.splitlines()[-1] if text else ""
if code == 124:
    summary = "TIMEOUT after 300 s"
print(json.dumps({"ok": code == 0, "summary": summary[-300:]}))
PY
rm -rf "$bt"
exit 0
