#!/usr/bin/env bash

set -euo pipefail
export NODE=seal
# shellcheck source=workflows/checks/lib.sh
. "$(dirname "$0")/lib.sh"
rm -rf "$R" .yose
mkdir -p "$R" .yose
[ -z "$(git status --porcelain)" ] || die "the slot is not clean" "$(git status --porcelain)"
git checkout -q -B "yose/$1"
base="$(git rev-parse HEAD)"
give base "$base"
note pass "$base"
finish "base $base"
