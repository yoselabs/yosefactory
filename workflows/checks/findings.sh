#!/usr/bin/env bash
# findings: what the run's own checks saw, as typed rows; no model, no tickets filed. Always exits 0: it reports, it does not judge.
set -euo pipefail
R="$(git rev-parse --absolute-git-dir 2>/dev/null || true)/yose"
if [ ! -f "$R/ledger.tsv" ]; then
    echo "finding	no-receipts	the run stopped before its first check"
    exit 0
fi
{
    awk -F'\t' '$2 == "fail" {n[$1]++; why[$1] = $3} END {for (k in n) if (n[k] >= 2) printf "finding\trepeated-failure\t%s failed %d times; last: %s\n", k, n[k], why[k]}' "$R/ledger.tsv" | sort
    awk -F'\t' '$2 == "pass" {last = $1} $2 == "pass" && $1 == "publish" {done = 1} END {if (!done) printf "finding\tnot-published\tthe last check to pass was %s\n", last}' "$R/ledger.tsv"
} | tee "$R/findings.tsv"
[ -s "$R/findings.tsv" ] || echo "no findings"
exit 0
