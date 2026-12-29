# Conductor protocol: one arm (direct or bugfix) on one case, standing in for `yose case run`

You are the conductor of ONE trial. You get: ARM (direct|bugfix), REPO (yosefactory|shelf), SLUG, TRIAL (run label, e.g. direct-<slug>).
Fixed paths: TRIALS=/mnt/project-files/experiments/trials/$REPO/$SLUG, ARMS=/mnt/project-files/experiments/arms, WORK=/tmp/runs/$TRIAL, OUT=/mnt/project-files/experiments/runs/$TRIAL.
Everything you or a stage agent does happens in $WORK/dest, with HOME=$WORK/home (mkdir it; export HOME and TMPDIR=$WORK/tmp for every command and tell stage agents to).

## Hard rules (a leak voids the run, so obey)
- The solver sees ONLY: $TRIALS/task.md, the checkout $WORK/dest, and the stage prompts in $ARMS. Never read: prep.sh, score.sh, proof.txt, anything under /tmp/w, /mnt/project-files/experiments/corpus or any other trials/ or runs/ directory, any git remote/GitHub, or the web. Never run score.sh. Do not use `gh`, `git fetch/clone/pull`, or network except what the checkout's own test command needs (uv/pip from caches). Stage agents get the same rules; put them in their prompt.
- The checkout is a fresh one-commit repo (base). Do not look for history; there is none.
- No questions to anyone. Nothing is ever committed by the agent; you commit with the helper only.

## Setup
1. `mkdir -p $WORK $OUT; export HOME=$WORK/home TMPDIR=$WORK/tmp; mkdir -p $HOME $TMPDIR; bash $TRIALS/prep.sh $WORK/dest` (record seconds). Run `git -C $WORK/dest rev-parse HEAD` as BASE. Add `.yose/` to `.git/info/exclude`; `mkdir $WORK/dest/.yose`.
2. Start a clock (`date +%s`), note the UTC start time.

## Stage execution
A "stage" = one fresh agent session. If you have an Agent tool, run each stage as a NEW subagent (model sonnet) whose prompt is: the stage prompt file from $ARMS read verbatim, then "## Task" + the contents of task.md, then (retries only) a section "## The previous attempt failed (attempt N); fix this" + failure text (last 4000 chars), then the hard rules above and "work only in $WORK/dest with HOME=$WORK/home; check files under .yose/ as the stage prompt says". If you have no Agent tool, do the stage yourself and mark stage_isolation=false. Tell stage agents to give a final answer containing any usage figures the tool returns; copy these into run.json (tokens, tool_uses, duration) when the Agent result includes them, else null.
Gate = `bash $TRIALS/gate.sh $WORK/dest` (json line; ok false means failed; include its summary as failure text). Scope/frozen checks = `bash $ARMS/arm_checks.sh ...` (run with bash, the mount is noexec).

## arm = direct
attempt k (k=1..3): stage `implement.md`. Then `arm_checks.sh scope $WORK/dest $BASE 400 justfile .config .github`; if ok, run gate; if both ok -> finished (state=done). If scope or gate fails and k<3: retry with the failure text. If k=3 fails: state=failed (name the node that failed).

## arm = bugfix
reproduce (attempt 1..3): stage `reproduce.md`. If the stage wrote .yose/blocked.md instead of repro.txt: state=blocked, stop (record its text). Else check red yourself: run the listed test ids with the case's own test runner (look at how $TRIALS/gate.sh invokes pytest and mimic it with the ids; do NOT read other scripts), each must FAIL on an assertion (not an import/collection/setup error) and only files under tests directories may differ from base (`arm_checks.sh scope ... 400 <non-test paths unknown: instead check with git diff --name-only that every changed path is a test file>`). Red fails -> retry reproduce with the failure text (max 3 attempts, then state=failed at node red). Commit with the helper; REPRO = that commit.
fix (attempt 1..3): stage `fix.md` with the red failure output as "Output of red". Then `arm_checks.sh frozen $WORK/dest $REPRO`, `arm_checks.sh scope $WORK/dest $REPRO 200 justfile .config pyproject.toml .github`, the listed repro ids must now all pass with no skips (run them), then gate. Any failure -> retry fix with the failure text (max 3 attempts; then state=failed at the failing node).

## Record (always, even on failure) in $OUT
- run.json: {trial, arm, repo, slug, state (done|failed|blocked|stuck|timeout), failed_node, failure_cause (one or two sentences: WHY it ended that way), stages:[{name, attempt, start_utc, seconds, result, usage}], total_seconds, stage_isolation (true|false), prep_seconds, base, final_commit, changed_lines, gate_ok, notes (anything odd, any sign you or a stage agent looked at forbidden places)}.
- final.patch: `git -C $WORK/dest diff $BASE HEAD` after your last commit (commit the final tree with the helper-style `git add -A -- . ':!.yose' ':!.venv'; git commit`), plus final.tar.gz of the changed files list is NOT needed.
- stages/<name>-<attempt>.md: the stage's final answer text (trim to 4 KB).
Your final answer to the caller: one line: `TRIAL <trial> state=<state> seconds=<n> failed_node=<node|-> cause=<short>`. Leave $WORK/dest in place (it is scored later by someone else). Overall time limit for the whole trial: 40 minutes; if exceeded, stop and record state=timeout.

## Addenda (learned in batch 1)
- Set a git identity in your HOME first: `git config --global user.name t; git config --global user.email t@x` (some repos' tests commit).
- The shared shelf venv (dest/.venv -> /tmp/w/venv-shelf) is read-only for you: never install into it, never replace the symlink. If a gate or test needs a package it lacks, install into a private venv under $WORK (`uv venv $WORK/v; uv pip install --python $WORK/v/bin/python <pkgs>`) and run tests with SHELF_PY=$WORK/v/bin/python; say so in notes.
- You will probably have no Agent tool: then run stages yourself in order, but write each stage's output files before starting the next, and in the fix stage do not reuse knowledge of the code beyond the repro tests and the failure text (record stage_isolation=false regardless).
- Do not open gate.sh to read it (it names solution identifiers); to run the visible gate just execute `bash $TRIALS/gate.sh $WORK/dest`. To run specific test ids, look at how a normal repo test command works (package tests dir, pytest) instead.
