#!/usr/bin/env bash
# seal <run>: start from a clean slot on the run's own branch and record the base commit every later proof is measured against.
NODE=seal
. "$(dirname "$0")/lib.sh"
exclude="$(git rev-parse --git-common-dir)/info/exclude"
mkdir -p "$(dirname "$exclude")"
grep -qx '.yose/' "$exclude" 2>/dev/null || printf '.yose/\n' >>"$exclude"
rm -rf "$R" .yose
mkdir -p "$R" .yose
[ -z "$(git status --porcelain)" ] || die "the slot is not clean" "$(git status --porcelain)"
git checkout -q -B "yose/$1"
git rev-parse HEAD >"$R/base"
note pass "$(cat "$R/base")"
echo "base $(cat "$R/base")"
