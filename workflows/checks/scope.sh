#!/usr/bin/env bash
# scope <max changed lines> <frozen path>...: the change is real, small, reported, and leaves what judges it alone. Then it is committed.
NODE=scope
. "$(dirname "$0")/lib.sh"
base="$(cat "$R/base")"
scope "$base" "$@"
git diff --cached --quiet HEAD || git commit -q -m "$(title)" -m "Made by yose run."
git rev-parse HEAD >"$R/verified"
note pass "$(cat "$R/verified")"
echo "scope: committed $(cat "$R/verified")"
