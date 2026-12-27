#!/usr/bin/env bash
# pack: put the verified change in one file for the reviewer and print only its outline: the next prompt is given this output.
set -euo pipefail
export NODE=pack
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
base="$(commit_of base)"
git diff "$base..HEAD" >.yose/diff.patch
tree="$(git rev-parse 'HEAD^{tree}')"
note pass "$tree"
git diff --stat "$base..HEAD"
echo "base $base"
finish "tree $tree"
