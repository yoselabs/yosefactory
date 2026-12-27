#!/usr/bin/env bash
# publish <run> <workflow> <base branch> [no-gate]: push the verified commit and open one draft pull request; run again, it finds the same one.
# The worker never pushes: only this step does, and only the commit the checks passed on.
set -euo pipefail
export NODE=publish
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
run="$1" workflow="$2" into="$3"
[ -z "$(git status --porcelain)" ] || die "the tree changed after it was verified" "$(git status --porcelain)"
base="$(commit_of base)"
verified="$(commit_of verified)"
[ "$(git rev-parse HEAD)" = "$verified" ] || die "HEAD is not the commit the checks passed on"
repro=""
if has_receipt repro; then
    repro="$(commit_of repro)"
    kept repro.txt
    git merge-base --is-ancestor "$base" "$repro" || die "the failing test was not committed on top of the base"
fi
git push -q -u origin "yose/$run"
if url="$(gh pr view "yose/$run" --json url --jq .url 2>/dev/null)" && [ -n "$url" ]; then
    note pass "$url"
    finish "$url"
fi
# shellcheck disable=SC2016 # the backticks are literal Markdown in the pull request body
{
    tail -n +2 .yose/pr.md
    printf '\n## Receipts\n\n| what | commit |\n|---|---|\n| base | %s |\n' "$base"
    [ -z "$repro" ] || printf '| failing test committed (red) | %s |\n' "$repro"
    printf '| checked and green | %s |\n' "$verified"
    [ -z "$repro" ] || printf '\nRed before the fix, green after: `%s`\n' "$(paste -sd' ' "$R/repro.txt")"
    printf '\nMade by `yose run %s`, workflow `%s`.' "$run" "$workflow"
    if [ "${4:-}" = no-gate ]; then printf ' No code changed, so the gate was not run.\n'; else printf ' The gate (`just check`) passed on the last commit.\n'; fi
} >"$R/body.md"
url="$(gh pr create --draft --base "$into" --head "yose/$run" --title "$(title)" --body-file "$R/body.md")"
note pass "$url"
finish "$url"
