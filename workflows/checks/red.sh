#!/usr/bin/env bash
# red <test path>...: the reproduction fails on the unfixed code, for a failed assertion, and only test files changed. Then it is committed.
set -euo pipefail
export NODE=red
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
base="$(commit_of base)"
[ -s .yose/repro.txt ] || die "no .yose/repro.txt: list the failing pytest ids there, one per line" "$(cat .yose/blocked.md 2>/dev/null || true)"
bad="$(grep -v '^[[:space:]]*$' .yose/repro.txt | grep -vE '^tests/[^[:space:]]+::[^[:space:]]+$' || true)"
[ -z "$bad" ] || die "every line of .yose/repro.txt must be a pytest id like tests/test_x.py::test_y" "$bad"
outside="$(changed "$base" | grep -vxF -f <(changed "$base" | under "$@") || true)"
[ -z "$outside" ] || die "only test files may change before the fix; put these back" "$outside"
[ -n "$(changed "$base")" ] || die "no test was added or changed"
run_tests .yose/repro.txt
[ "$code" -eq 1 ] || die "the reproduction must fail on the unfixed code (pytest exit 1); it exited $code" "$out"
summary="$(printf '%s\n' "$out" | tail -n 1)"
if grep -qE 'passed|error|skipped|xfailed|xpassed|deselected' <<<"$summary"; then
    die "every listed test must fail by a failed assertion, none passing, erroring or skipped; got: $summary" "$out"
fi
git add -A
git commit -q -m "Reproduce the bug with a failing test" -m "Red on $base. Made by yose run."
cp .yose/repro.txt "$R/repro.txt"
give repro "$(git rev-parse HEAD)"
keep repro.txt
note pass "$(git rev-parse HEAD)"
printf '%s\n' "$out" | tail -c 3000
finish "red: the tests above fail on the unfixed code and are committed; they are frozen from here"
