#!/usr/bin/env bash
# baseline <test path>...: on the untouched tree, record what a refactor must leave as it is: the collected test ids, a green suite
# and its summary, and the public API of every tracked .py file outside the test paths (api_dump.py). Recorded outside the tree.
set -euo pipefail
export NODE=baseline
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
here="$(dirname "$0")"
ids="$(uv run pytest --collect-only -q -p no:cacheprovider 2>&1)" || die "the tests cannot be collected on the untouched code" "$ids"
printf '%s\n' "$ids" | grep '::' | sort >"$R/tests.txt" || die "no test was collected: a refactor needs tests to hold it" "$ids"
run_tests /dev/null # no ids: the whole suite
[ "$code" -eq 0 ] || die "the suite is not green on the untouched code (pytest exit $code): a refactor needs a green start" "$out"
printf '%s\n' "$out" | tail -n 1 | sed -E 's/, [0-9]+ warnings?//' >"$R/summary.txt"
python3 "$here/api_dump.py" "$@" >"$R/api.txt"
[ -z "$(git status --porcelain)" ] || die "running the tests leaves files in the tree; ignore them first" "$(git status --porcelain)"
keep tests.txt
keep summary.txt
keep api.txt
note pass "$(wc -l <"$R/tests.txt") tests, $(wc -l <"$R/api.txt") public names"
finish "baseline: $(wc -l <"$R/tests.txt") tests collected, $(cat "$R/summary.txt"); $(wc -l <"$R/api.txt") public names recorded"
