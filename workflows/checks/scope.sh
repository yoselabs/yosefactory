#!/usr/bin/env bash
# scope <max changed lines> <frozen path>...: the change is real, small, reported, and leaves what judges it alone. Then it is committed.
set -euo pipefail
export NODE=scope
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
base="$(commit_of base)"
scope "$base" "$@"
git diff --cached --quiet HEAD || git commit -q -m "$(title)" -m "Made by yose run."
give verified "$(git rev-parse HEAD)"
note pass "$(git rev-parse HEAD)"
finish "scope: committed $(git rev-parse HEAD)"
