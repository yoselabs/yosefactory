#!/usr/bin/env bash
# report <run> <max words>: nothing in the tree changed and the report's citations hold at the base commit. Then the report alone is committed.
NODE=report_check
. "$(dirname "$0")/lib.sh"
run="$1" max="$2" base="$(cat "$R/base")" kept="docs/investigations/$1.md"
# Back to the base whatever was committed since (by the worker, or by this script on an earlier visit), so everything shows as a change.
git reset -q "$base"
git cat-file -e "$base:$kept" 2>/dev/null || rm -f "$kept"
[ -s .yose/report.md ] || die "no report: write .yose/report.md as the prompt says"
touched="$(changed "$base")"
[ -z "$touched" ] || die "an investigation changes no file: restore the tracked ones, delete the new ones, keep notes under .yose/" "$touched"
problems="$(python3 "$(dirname "$0")/report_check.py" "$base" "$max" .yose/report.md)" ||
    die "the report has the problems listed above; fix each and rewrite .yose/report.md" "$problems"
mkdir -p "$(dirname "$kept")"
cp .yose/report.md "$kept"
cp .yose/report.md .yose/pr.md
git add -- "$kept"
git commit -q -m "$(title)" -m "Investigation report; no other file changed. Made by yose run."
git rev-parse HEAD >"$R/verified"
note pass "$(cat "$R/verified")"
echo "report_check: citations hold at $base; report committed as $kept"
