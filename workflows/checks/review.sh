#!/usr/bin/env bash
# review: the reviewer changed nothing, and what it found is printed in the pull request. It is advisory: a verdict never fails this
# check and never sends work back. A review that is missing or about another tree is asked for once more, then reported as unavailable.
set -euo pipefail
export NODE=review_check
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
[ -z "$(git status --porcelain)" ] || die "the reviewer must not change the tree; put every file back as it was" "$(git status --porcelain)"
[ "$(git rev-parse HEAD)" = "$(commit_of verified)" ] || die "the reviewer must not commit; HEAD is not the commit the checks passed on"
tree="$(git rev-parse 'HEAD^{tree}')"
earlier="$(awk -F'\t' -v n="$NODE" '$1 == n && $2 == "fail" {c++} END {print c + 0}' "$R/ledger.tsv")"
# The script prints the section for the pull request and exits 0, or prints why the review cannot be used and exits 3.
set +e
section="$(
    python3 - "$tree" <<'PY' 2>&1
import json, os, sys
def no(why):
    print(why)
    sys.exit(3)
tree = sys.argv[1]
try:
    review = json.load(open(".yose/review.json", encoding="utf-8"))
except OSError:
    no("the reviewer left no .yose/review.json")
except ValueError as error:
    no(f".yose/review.json is not JSON: {error}")
if not isinstance(review, dict):
    no(".yose/review.json must be an object")
if review.get("tree") != tree:
    no(f".yose/review.json is about tree {review.get('tree')!r}, not the reviewed tree {tree}")
verdict, findings = review.get("verdict"), review.get("findings")
if verdict not in ("pass", "fail"):
    no('verdict must be "pass" or "fail"')
if not isinstance(findings, list) or len(findings) > 5:
    no("findings must be a list of at most 5")
lines = []
for f in findings:
    if not isinstance(f, dict) or f.get("severity") not in ("blocker", "minor"):
        no(f'every finding needs a severity of "blocker" or "minor": {f!r}')
    if not isinstance(f.get("file"), str) or not os.path.isfile(f["file"]) or type(f.get("line")) is not int or f["line"] < 1:
        no(f"every finding needs evidence, a file in the tree and a line: {f!r}")
    if not isinstance(f.get("problem"), str) or not f["problem"].strip():
        no(f"every finding needs a problem: {f!r}")
    lines.append(f"- {f['severity']} `{f['file']}:{f['line']}`: {' '.join(f['problem'].split())[:400]}")
blockers = sum(f["severity"] == "blocker" for f in findings)
if (verdict == "fail") != (blockers > 0):
    no(f"verdict {verdict} does not agree with {blockers} blocker findings: fail means at least one blocker, pass means none")
print(f"Verdict: **{verdict}**. A fresh reviewer read the diff at tree `{tree}`; its word does not block this pull request.\n")
print("\n".join(lines) if lines else "No findings.")
PY
)"
code=$?
set -e
verdict="$(printf '%s\n' "$section" | sed -n '1s/^Verdict: \*\*\([a-z]*\)\*\*.*/\1/p')"
if [ "$code" -ne 0 ]; then
    [ "$earlier" -gt 0 ] || die "no usable review: $(printf '%s\n' "$section" | tail -n 1); write .yose/review.json as the prompt says, tree $tree"
    verdict=unavailable
    section="Verdict: **unavailable**. Nobody reviewed this change: $(printf '%s\n' "$section" | tail -n 1 | cut -c1-300)."
fi
[ -s .yose/pr.md ] || die "the report .yose/pr.md is gone"
kept="$(awk '/^## Review \(advisory\)$/ {exit} {print}' .yose/pr.md)" # run again, the section is replaced, not added twice
printf '%s\n\n## Review (advisory)\n\n%s\n' "$kept" "$section" >.yose/pr.md
note pass "$verdict"
finish "review_check: $verdict"
