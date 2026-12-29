#!/bin/bash
# usage: score_run.sh <repo> <slug> <trial>  -> runs gate (as left) then hidden check in place; writes runs/<trial>/score.json
repo=$1; slug=$2; trial=$3; T=/mnt/project-files/experiments/trials/$repo/$slug; D=/tmp/runs/$trial/dest; O=/mnt/project-files/experiments/runs/$trial
[ -d "$D" ] || { echo "{\"trial\":\"$trial\",\"missing\":true}" > $O/score.json; exit 0; }
g=$(bash $T/gate.sh $D | tail -1); s=$(bash $T/score.sh $D | tail -1)
python3 - "$trial" "$g" "$s" > $O/score.json <<'P'
import json,sys
print(json.dumps({"trial":sys.argv[1],"gate":json.loads(sys.argv[2]) if sys.argv[2].startswith("{") else sys.argv[2],"hidden":json.loads(sys.argv[3]) if sys.argv[3].startswith("{") else sys.argv[3]}))
P
cat $O/score.json
