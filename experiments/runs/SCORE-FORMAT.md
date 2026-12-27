# Trial score format (v1), written by `arms/score_run.sh` to runs/<trial>/score.json
{"trial": "<arm>-<slug>",
 "gate":   {"ok": bool, "summary": "last pytest line"},          // visible gate as the solver left it
 "hidden": {"pass": bool, "passed": n, "failed": n, "errors": n, "seconds": s, "tail": "last 300 chars"}}  // hidden tests over the final tree
`hidden.pass` is the verdict. run.json beside it has state (done|failed|blocked|stuck|timeout), failure_cause, stages, changed_lines. An exporter can read `hidden.pass` as the trial's {"pass": bool}.
