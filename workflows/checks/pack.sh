#!/usr/bin/env bash

set -euo pipefail
export NODE=pack
# shellcheck source=workflows/checks/lib.sh
. "$(dirname "$0")/lib.sh"
base="$(commit_of base)"
git diff "$base..HEAD" >.yose/diff.patch
tree="$(git rev-parse 'HEAD^{tree}')"
note pass "$tree"
git diff --stat "$base..HEAD"
echo "base $base"
finish "tree $tree"
