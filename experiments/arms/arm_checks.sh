#!/bin/bash
# usage: arm_checks.sh scope <dest> <base_commit> <max_lines> [frozen_path_prefix...]
#        arm_checks.sh frozen <dest> <commit> [path_regex]   (tests unchanged since <commit>)
# Generic checks the stand-in runs after a stage. Prints one json line {"ok":bool,"why":"..."}.
cmd=$1; dest=$2; cd "$dest" || exit 2
git config user.email t@x; git config user.name t
case $cmd in
scope)
  base=$3; max=$4; shift 4
  git add -A -- . ':!.yose' ':!.venv' >/dev/null 2>&1
  n=$(git diff --cached --numstat "$base" | awk '{a+=$1+$2} END{print a+0}')
  [ "$n" -gt 0 ] || { echo '{"ok":false,"why":"no change"}'; exit 0; }
  [ "$n" -le "$max" ] || { echo "{\"ok\":false,\"why\":\"$n changed lines, limit $max\"}"; exit 0; }
  for p in "$@"; do
    if git diff --cached --name-only "$base" | grep -q "^$p"; then echo "{\"ok\":false,\"why\":\"frozen path touched: $p\"}"; exit 0; fi
  done
  git commit -q -m "stage commit" >/dev/null 2>&1
  echo "{\"ok\":true,\"why\":\"$n changed lines\"}";;
frozen)
  c=$3; re=${4:-'(^|/)tests?/'}
  git add -A -- . ':!.yose' ':!.venv' >/dev/null 2>&1
  bad=$(git diff --cached --name-only "$c" | grep -E "$re")
  [ -z "$bad" ] && echo '{"ok":true,"why":"tests unchanged"}' || echo "{\"ok\":false,\"why\":\"tests changed: $(echo $bad | tr '\n' ' ')\"}";;
esac
