#!/usr/bin/env bash

set -euo pipefail
export NODE=proof
# shellcheck source=workflows/checks/lib.sh
. "$(dirname "$0")/lib.sh"
repro="$(commit_of repro)"
kept repro.txt
scope "$repro" "$@"
run_tests "$R/repro.txt"
summary="$(printf '%s\n' "$out" | tail -n 1)"
[ "$code" -eq 0 ] || die "the reproduction still fails (pytest exit $code)" "$out"
if grep -qE 'failed|error|skipped|xfailed|xpassed|deselected' <<<"$summary"; then
    die "every reproduction test must pass, none skipped; got: $summary" "$out"
fi
git diff --cached --quiet HEAD || git commit -q -m "$(title)" -m "Green on the tests that were red at $repro. Made by yose run."
give verified "$(git rev-parse HEAD)"
note pass "$(git rev-parse HEAD)"
finish "proof: $summary; red at $repro, green at $(git rev-parse HEAD)"
