# shelf trials, set D (second round, harder cases, packages n-z)

Six cases, all finished with proof (proof.txt in each trial directory, run 2026-12-27 on Linux x86_64, Python 3.12.3, pytest 9.2.0, git 2.43.0). Corpus entries are in `corpus/shelf/<slug>/` (case.json, hidden/, validation.txt = the same proof).

| case | package | kind | source change | base score | solution score | gate on base | prep s | score s (base / solution) |
|---|---|---|---|---|---|---|---|---|
| static-page-check-page-rules | static-page-check | feature | 2 files, +154/-1 | fail: 0 passed, 0 failed, 1 errors | pass: 7 passed | ok, 12 passed in 0.14s | 3 | 1 / 1 |
| test-reach-record-drift | test-reach | feature | 3 files, +124/-2 | fail: 0 passed, 0 failed, 1 errors | pass: 6 passed | ok, 5 passed, 3 warnings in 1.78s | 3 | 1 / 3 |
| task-spec-linked-files | task-spec | feature | 4 files, +150/-8 | fail: 0 passed, 0 failed, 1 errors | pass: 15 passed | ok, 37 passed in 0.41s | 3 | 1 / 2 |
| sqlite-resource-schema-transactions | sqlite-resource | feature | 2 files, +192/-7 | fail: 0 passed, 0 failed, 1 errors | pass: 12 passed | ok, 14 passed in 1.50s | 3 | 1 / 2 |
| verbs-outcome-shared-mcp | verbs | feature | 5 files, +179/-11 | fail: 14 passed, 9 failed, 0 errors | pass: 23 passed | ok, 182 passed, 1 deselected in 6.44s | 1 | 3 / 3 |
| stream-proc-capture-bytes-drain | stream-proc | bug fix | 1 files, +123/-74 | fail: 8 passed, 4 failed, 0 errors | pass: 12 passed | ok, 63 passed, 5 skipped in 14.35s | 1 | 39 / 10 |

The first five were prepared and scored at the same time on this machine; stream-proc was run alone.

## How to run (the project mount is noexec: call the scripts with `bash`)

    bash trials/shelf/<slug>/prep.sh <dest> [--at solution]
    bash trials/shelf/<slug>/gate.sh <dest>
    bash trials/shelf/<slug>/score.sh <dest>

The scripts are the set A scripts with one change: PYTHONPATH holds every `packages/*/src` of dest (the package under test first), because these packages import sibling shelf packages. `dest/.venv` is a symlink to the shared venv.

## Added to the shared venv /tmp/w/venv-shelf (additive only)

`aiosqlite==0.22.1` (sqlite-resource), `coverage==7.15.0` (test-reach), `fastmcp==3.4.4` with its dependencies, among them mcp, starlette, uvicorn (verbs). Versions are the ones in the repo's uv.lock at the verbs solution commit.

## Considered and not used

- stream-proc `fbc683fde5` (run_registered): the solution itself fails 3 of 34 tests in this container (`group_alive` stays true after the run), so it cannot be scored here.
- sqlite-sidecar `51803a0e62`: validates (base 6 failed, solution 7 passed) but half of the change is in sqlite-store, a package already used; kept as a spare, not frozen.
- stream-proc `afcac63b35` (Pump) and `6770fdc86e`, verbs `54d2788809`: change two or more packages at once; not attempted in the time.

## Caveats that can change a score

1. All caveats of INDEX-A apply (solution reachable through `$SHELF_REPO` and prep.sh; shared writable venv; a solver-added `conftest.py` is loaded; score.sh leaves the hidden tests in dest; root gates are not run).
2. Every case except stream-proc fails on base at import (new names), so the base count is "1 error". The task.md Interface section is required reading: the tests import exact names and compare exact message strings (static-page-check, test-reach line format, task-spec rule names).
3. stream-proc-capture-bytes-drain: real child processes and wall-clock bounds of 10 to 30 s. Under heavy parallel load a correct solution can fail; score it with few copies at once. Base takes about 40 s because of the bug, a wrong solution can take longer (300 s timeout).
4. verbs-outcome-shared-mcp: 14 of 23 hidden tests pass on base. gate.sh deselects one visible test (`test_importing_verbs_pulls_in_neither_fastmcp_nor_starlette`) because it runs `python -I -c "import verbs"`, which needs verbs installed and this harness uses PYTHONPATH; so the "import verbs stays light" rule is stated in the ticket but not checked. Depends on fastmcp 3.4.4 behaviour (schema, strict_input_validation); another fastmcp version may fail a correct solution.
5. sqlite-resource-schema-transactions: two messages come from sqlite-store (`update it`, `caller-owned transaction`); a solution that re-implements cas_update instead of using sqlite-store's must reproduce them. The ticket says so only as "sqlite-store's own message".
6. task-spec-linked-files: the orphan test relies on the runner's `list` answer including closed tasks; a solution that reuses the existing live-task fetch (which drops closed rows) fails it, as intended. Needs a `git` binary.
7. test-reach-record-drift: runs pytest inside pytest; the last test rewrites a test file and measures again in the same process, so module caching matters. Needs coverage 7.15.
8. static-page-check-page-rules: the same commit also created the package static-kit; it is not part of the case. The reduced-motion check is only tested by which files are flagged, not by message text.
9. PYTHONPATH covers all sibling packages from dest, so a solver's edit to a sibling package changes the result too.
10. The venv Python is 3.12.3 (INDEX-A says 3.13; the venv reports 3.12.3 today).
