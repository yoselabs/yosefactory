#!/usr/bin/env bash
# accept <max changed lines> <frozen path>...: every acceptance criterion names a test that exists, the change has code and tests,
# and it is small, reported and leaves what judges it alone. Then it is committed. Whether the tests pass is the gate's job, next.
set -euo pipefail
export NODE=accept
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
base="$(commit_of base)"
rm -f .yose/review.json .yose/diff.patch # a review of an earlier commit says nothing about this one
[ -s .yose/accept.json ] || die "no criteria: write .yose/accept.json as the prompt says"
ids="$(
    python3 - <<'PY' 2>&1
import json, sys
try:
    rows = json.load(open(".yose/accept.json", encoding="utf-8"))
except ValueError as error:
    sys.exit(f"not JSON: {error}")
if not isinstance(rows, list) or not rows:
    sys.exit("it must be a list with at least one criterion")
seen = set()
for row in rows:
    if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip() for k in ("id", "text")):
        sys.exit(f"every row needs an id and a text: {row!r}")
    if row["id"] in seen:
        sys.exit(f"id {row['id']} is used twice")
    seen.add(row["id"])
    tests = row.get("tests")
    if not isinstance(tests, list) or not tests:
        sys.exit(f"{row['id']} names no test")
    for test in tests:
        if not isinstance(test, str) or not test.strip() or test.startswith("-") or "\n" in test:
            sys.exit(f"{row['id']}: {test!r} is not a pytest id")
        print(test)
PY
)" || die ".yose/accept.json is not usable: $ids"
mapfile -t ids < <(printf '%s\n' "$ids" | sort -u)
set +e
out="$(uv run pytest --collect-only -q -p no:cacheprovider "${ids[@]}" 2>&1)"
code=$?
set -e
out="$(printf '%s\n' "$out" | sed -E 's/ in [0-9.]+s( \([0-9:]+\))?//')"
[ "$code" -eq 0 ] || die "a test named in .yose/accept.json does not exist (pytest --collect-only exit $code); name tests that are there" "$out"
touched="$(changed "$base")"
[ -n "$(printf '%s\n' "$touched" | under tests)" ] || die "no file under tests/ was changed: a feature comes with its tests"
{ [ -n "$touched" ] && grep -qv '^tests/' <<<"$touched"; } || die "only tests/ was changed: the behaviour itself is missing"
scope "$base" "$@"
git diff --cached --quiet HEAD || git commit -q -m "$(title)" -m "Made by yose run."
give verified "$(git rev-parse HEAD)"
note pass "$(git rev-parse HEAD)"
finish "accept: ${#ids[@]} tests named by the criteria exist; committed $(git rev-parse HEAD)"
