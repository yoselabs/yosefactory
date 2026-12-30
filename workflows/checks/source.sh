#!/usr/bin/env bash

set -euo pipefail
export NODE=source
# shellcheck source=workflows/checks/lib.sh
. "$(dirname "$0")/lib.sh"
kept="docs/intake/$1" skill="$(dirname "$0")/../../skills/yose-shape"
[ -n "$2" ] || die "the message is empty: there is nothing to shape"
mkdir -p "$kept" .yose
printf '%s' "$2" >"$kept/source.txt"
cp "$kept/source.txt" "$R/source.txt"

[ -f "$skill/SKILL.md" ] || die "the shaping skill is not beside the workflows (expected $skill/SKILL.md)"
rm -rf .yose/yose-shape
cp -R "$skill" .yose/yose-shape
keep source.txt
note pass "$(sha256sum "$kept/source.txt" | cut -d' ' -f1)"
finish "The message is in $kept/source.txt ($(wc -c <"$kept/source.txt" | tr -d ' ') bytes). The method is in .yose/yose-shape/SKILL.md. Write $kept/record.json."
