#!/usr/bin/env bash

set -euo pipefail
export NODE=preserve
# shellcheck source=workflows/checks/lib.sh
. "$(dirname "$0")/lib.sh"
here="$(dirname "$0")"
base="$(commit_of base)"
kept api.txt
kept tests.txt
kept summary.txt
max="$1"
shift
tests=()
while [ $# -gt 0 ] && [ "$1" != -- ]; do tests+=("$1") && shift; done
shift || true
scope "$base" "$max" "${tests[@]}" "$@"

diff="$(git diff --cached "$base")"
for mark in 'pragma: no cover' 'type: ignore' 'pyrefly: ignore' 'noqa'; do
    added="$(printf '%s\n' "$diff" | grep -E '^\+([^+]|$)' | grep -cF "$mark" || true)"
    removed="$(printf '%s\n' "$diff" | grep -E '^-([^-]|$)' | grep -cF "$mark" || true)"
    [ "$added" -le "$removed" ] || die "the change adds '$mark' ($added added, $removed removed); a refactor silences no check" \
        "$(printf '%s\n' "$diff" | grep -E '^\+([^+]|$)' | grep -F "$mark")"
done

python3 "$here/api_dump.py" "${tests[@]}" >"$R/api.now.txt"
delta="$(diff -u --label before "$R/api.txt" --label after "$R/api.now.txt" || true)"
[ -z "$delta" ] || die "the public API changed (- before, + after); keep every public name and signature, and start new names with _" "$delta"

ids="$(uv run pytest --collect-only -q -p no:cacheprovider 2>&1)" || die "the tests can no longer be collected" "$ids"
delta="$(diff -u --label before "$R/tests.txt" --label after <(printf '%s\n' "$ids" | grep '::' | sort) || true)"
[ -z "$delta" ] || die "the collected tests changed (- before, + after)" "$delta"

run_tests /dev/null
[ "$code" -eq 0 ] || die "behaviour changed: the suite that was green before the refactor fails now (pytest exit $code)" "$out"
summary="$(printf '%s\n' "$out" | tail -n 1 | sed -E 's/, [0-9]+ warnings?//')"
[ "$summary" = "$(cat "$R/summary.txt")" ] || die "the test counts changed: before '$(cat "$R/summary.txt")', now '$summary'" "$out"

git diff --cached --quiet HEAD || git commit -q -m "$(title)" -m "Same tests, same results, same public API as $base. Made by yose run."
give verified "$(git rev-parse HEAD)"
note pass "$(git rev-parse HEAD)"
finish "preserve: $summary; public API and tests as at $base; committed $(git rev-parse HEAD)"
