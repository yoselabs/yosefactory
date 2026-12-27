# Trial harness, round C: five harder cases from yoselabs/yosefactory (v2 codebase)

All five are finished and proven (proof.txt in each folder: base scores pass:false, solution scores pass:true, gate ok on the base). Files: `corpus/yosefactory/<slug>/` (case.json, hidden/, validation.txt) and `trials/yosefactory/<slug>/` (task.md, prep.sh, score.sh, gate.sh, proof.txt).

Call the scripts through bash (the project mount does not allow executing files): `bash prep.sh <dest>`, `bash gate.sh <dest>`, `bash score.sh <dest>`.

| slug | base -> solution | commit size (source only) | environment | base + hidden | solution | prep | score base / solution | gate on base |
|---|---|---|---|---|---|---|---|---|
| first-scripted-run | 1867684 -> 133b544 | 9 files +249 -9 (4 files +102 -2) | base lock | pass:false, 4 passed 2 failed 0 errors | pass:true, 6 passed 0 failed 0 errors | 1.479 s | 35.87 s / 6.33 s | 25 passed in 11.35s |
| agent-executor | 133b544 -> 4ed617d | 5 files +152 -1 (2 files +48 -1) | solution lock in base venv | pass:false, 0 passed 0 failed 1 errors | pass:true, 3 passed 0 failed 0 errors | 4.327 s | 2.29 s / 3.03 s | 27 passed in 14.97s |
| slot-pool | 524aa46 -> eda0c2a | 4 files +263 -28 (1 files +127 -0) | solution lock in base venv | pass:false, 0 passed 0 failed 1 errors | pass:true, 4 passed 0 failed 0 errors | 2.981 s | 1.68 s / 4.54 s | 4 passed in 0.09s |
| rerunnable-cases | ded3ecc -> a28f9f9 | 3 files +221 -6 (2 files +137 -6) | base lock | pass:false, 0 passed 0 failed 1 errors | pass:true, 3 passed 0 failed 0 errors | 1.476 s | 2.21 s / 7.05 s | 18 passed in 8.49s |
| case-trials-on-runner | 5392cd0 -> 0051cb4 | 4 files +166 -16 (3 files +121 -16) | base lock | pass:false, 4 passed 1 failed 0 errors | pass:true, 5 passed 0 failed 0 errors | 1.471 s | 5.51 s / 5.34 s | 45 passed in 23.95s |

Times are with a warm uv cache and all five cases running at once.

## What is new against the first round

- Three of the five are commits the first round skipped because they change `pyproject.toml` and `uv.lock` with the code: 133b544 (first-scripted-run), 4ed617d (agent-executor), eda0c2a (slot-pool).
- first-scripted-run: the dependency change only moves two packages from the dev group to the main list; the base's own `uv sync --frozen` already installs them, so the base lock is used as is.
- agent-executor and slot-pool: the commit adds packages. prep.sh leaves the tree exactly as the base commit and builds `<dest>/.venv` from the SOLUTION commit's lock: it writes that commit's `pyproject.toml` and `uv.lock` to a temp dir, runs `uv export --frozen --no-emit-project --no-hashes` there, `uv venv --python 3.12 <dest>/.venv`, `uv pip install -r` the exported list, then `uv pip install --no-deps -e <dest>`. Same steps for `--at solution`.
- Every proof.txt also shows: base tree + only the solution's `src/` (dependency files untouched) scores pass:true. So no score depends on the solver editing `pyproject.toml` or `uv.lock`.
- score.sh and gate.sh run `<dest>/.venv/bin/python -m pytest` with `<dest>/.venv/bin` first on PATH, never `uv run` (which would re-sync a solution-lock venv back to the base lock).
- task.md has an Environment section saying the venv is complete and, for the two solution-lock cases, not to run `uv sync` / `uv run`.

## What can change a score

- A solver that runs `uv sync` or `uv run` in agent-executor or slot-pool removes any-agent / any-lease / git-porcelain from the venv. score.sh first imports the needed packages; if that fails it prints pass:false, errors:1 and a tail starting `ENVIRONMENT BROKEN` (exit code path 97), so it can be told from a wrong solution (shown in agent-executor/proof.txt). It is still scored as a fail.
- prep needs `/tmp/bin/uv`, the clone at `/tmp/w/mine-yosefactory` (override `YOSEFACTORY_SRC`) and a warm uv cache or network: shelf packages come from git tags of github.com/yoselabs/shelf.
- Run gate.sh before score.sh: score.sh overwrites test files, after it the gate also runs the hidden tests.
- first-scripted-run: the hidden end-to-end test starts `python -m yosefactory run` twice and SIGKILLs the first run. It waits up to 30 s for a marker file, so a failing score takes 30-40 s (a passing one 6 s); a solution that hangs on resume can take up to 150 s. It needs `just` from the venv on PATH (score.sh sets it) and real git. Under heavy machine load the 30 s wait could expire for a correct solution; not seen with five cases in parallel.
- case-trials-on-runner: one of the five hidden tests carries the whole case (4 already pass on the base). All-or-nothing; the two new verbs in app.py are not checked at all.
- rerunnable-cases, slot-pool, agent-executor fail at import on the base (new module), so other module or function names score 0 passed, errors:1. task.md lists the names.
- agent-executor: the hidden tests only see a fake `claude` script on PATH; a solution that calls `claude` itself and parses its JSON without any-agent would also pass. Registration of the executor in `yose run` is not checked.
- slot-pool: the ticket asks to build on any-lease and git-porcelain; a solution with its own `flock` and plain `git worktree` calls could pass too. One test starts a child python that leases a slot and exits without releasing.
- rerunnable-cases: only the environment-digest drift is tested, not the HEAD check; file layout under `<root>/<id>/` is free.
- Tickets were written from the commit and its tests, not from a real ticket. They are long (the behaviour is wide) and quote names, paths and JSON keys the hidden tests match on.
- Each fail-then-pass was recorded once with the final scripts (plus one earlier exploratory run of the same tests with the same counts for the three lock-changing commits). The first round recorded two or three rounds per case.

## Not done

- a2sdlc / v1 era (April 2026, `packages/engine`): not attempted in this round; time went to the v2 lock-changing commits. Whether its tests run offline is still unknown.
- bd14e14 (resume, v2): left out. The commit also adds pytest settings to `pyproject.toml` (`asyncio_mode = auto`) that its async tests need, so the hidden tests would depend on a config file change, and the source change is 52 lines.
- cd069ac (yose verbs, v2): not tried; 68 source lines against a 1413-line lock change, would need the same solution-lock prep.
- 48c8921 (verification step, new module, 101 lines): not tried; base-lock case, a candidate for a next round.
- A larger combined case (base ded3ecc, solution 0051cb4, the whole case module with its five tests) was considered and not built; it would overlap isolate-case-trials and the two case cases here.
