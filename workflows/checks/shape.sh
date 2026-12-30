#!/usr/bin/env bash
# shape <run>: only docs/intake/<run>/ changed, the stored message is untouched and the shape gate finds nothing wrong with the record.
# Then the intake folder alone is committed. A ticket held behind a question passes: the question goes into the pull request.
set -euo pipefail
export NODE=shape_check
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
run="$1" base="$(receipt base)" kept="docs/intake/$1" here="$(cd "$(dirname "$0")" && pwd)"
# Back to the base whatever was committed since (by the worker), so everything shows as a change.
git cat-file -e "$base^{commit}" 2>/dev/null || die "the recorded base commit $base is not in this repository"
kept source.txt
git reset -q "$base"
if ! cmp -s "$R/source.txt" "$kept/source.txt"; then
    mkdir -p "$kept"
    cp "$R/source.txt" "$kept/source.txt"
    die "$kept/source.txt holds the owner's words and was changed or removed; it has been put back: never edit it, quote from it as it is"
fi
touched="$(changed "$base" | grep -v "^$kept/" || true)"
[ -z "$touched" ] || die "shaping changes nothing outside $kept/: restore the tracked files, delete the new ones, keep notes under .yose/" "$touched"
[ -s "$kept/record.json" ] || die "no record: write $kept/record.json as the prompt says"
# The factory's own Python judges, never the slot's: the slot may hold another yosefactory, or none.
if [ -x "$here/../../.venv/bin/python" ]; then
    gate=("$here/../../.venv/bin/python" -P -m yosefactory)
elif command -v yose >/dev/null; then
    gate=(yose)
else
    gate=(python3 -P -m yosefactory)
fi
verdict="$("${gate[@]}" shape gate --intake "$PWD/$kept" 2>&1)" || die "the shape gate could not run" "$verdict"
# pr.md when the record is ok (exit 0); the findings, one per line, when it is not (exit 1).
said="$(
    python3 - "$kept/record.json" 3<<<"$verdict" <<'PY'
import json, os, sys

verdict = json.load(os.fdopen(3))
if not verdict["ok"]:
    print("\n".join(f"{f['rule']} {f['where']}: {f['why']}" for f in verdict["findings"]))
    sys.exit(1)
record = json.load(open(sys.argv[1], encoding="utf-8"))
titles = {t["key"]: t["title"] for t in record["tickets"]}
decisions = {d["id"]: d for d in record["decisions"]}
states = verdict["tickets"]
held = sum(s["state"] == "held" for s in states)
lines = [f"# Shape: {len(states) - held} ready, {held} held", "", "## Tickets", ""]
for s in states:
    waits = f", waits on {', '.join(s['waits_on'])}" if s["waits_on"] else ""
    lines.append(f"- {s['key']} [{s['state']}{waits}] {titles[s['key']]}")
lines += [*([] if states else ["none"]), "", "## Questions", ""]
for name in verdict["asked"]:
    d = decisions[name]
    chosen = next(o["label"] for o in d["options"] if o["id"] == d["chose"])
    lines.append(f"- {name}: {d['says']} Recommended: {chosen}")
lines += [f"- {name} (waiting, not asked yet): {decisions[name]['says']}" for name in verdict["parked"]]
if not verdict["asked"] and not verdict["parked"]:
    lines.append("none")
lines += ["", "## Read-back", "", "```", verdict["digest"].rstrip("\n"), "```"]
print("\n".join(lines))
PY
)" || die "the shape gate found the problems listed above; fix each in $kept/record.json, never by dropping what the owner said" "$said"
printf '%s\n' "$said" >.yose/pr.md
git add -- "$kept"
git commit -q -m "$(title)" -m "Shaped record for intake $run; no other file changed. Made by yose run."
give verified "$(git rev-parse HEAD)"
note pass "$(git rev-parse HEAD)"
finish "shape_check: $(title | sed 's/^Shape: //'); record committed under $kept"
