# shelf trials, set A

Seven cases, all finished with proof (proof.txt in each directory, run 2026-12-27 on Linux x86_64, Python 3.13.18, pytest 9.2.0, git 2.43.0).

| case | base score | solution score | gate on base | prep s | score s |
|---|---|---|---|---|---|
| any-markdown-unclosed-wikilink | fail: 30 passed, 1 failed | pass: 31 passed | ok, 91 passed | 2 | 2-3 |
| llm-wobble-optional-tolerance | fail: 26 passed, 4 failed | pass: 30 passed | ok, 27 passed | 2 | 2 |
| verb-cli-choice-flags-of | fail: 1 collection error | pass: 9 passed | ok, 26 passed | 2-3 | 2-4 |
| git-porcelain-commit-paths-moved-ignored | fail: 21 passed, 2 failed | pass: 23 passed | ok, 29 passed (12 s) | 1-2 | 7-9 |
| http-fetch-breaker-never-opens | fail: 38 passed, 2 failed | pass: 40 passed | ok, 38 passed | 2 | 2-4 |
| page-tsv-encoder-guards | fail: 3 passed, 7 failed | pass: 10 passed | ok, 17 passed | 2 | 2-4 |
| yaml-merge-new-package | fail: 2 collection errors | pass: 15 passed | ok, "no tests yet" (package absent on base) | 2 | 3 |

Times are from seven cases prepared and scored at the same time on 4 cores.

Dropped (not attempted, known problems in the corpus): jsonl-log-cursor-retention, record-mine-definition-list.

## How the scripts work

- `prep.sh <dest> [--at solution]`: `git archive <commit> | tar -x` from `$SHELF_REPO` (default `/tmp/w/mine-shelf`), then `git init` + one commit with a fixed author and date. It checks that the new commit's tree hash equals the source commit's tree hash. The whole repo tree is there, so sibling packages (lean-wire for page-tsv) are present. `dest/.venv` is a symlink to the shared venv `$SHELF_VENV` (default `/tmp/w/venv-shelf`), listed in `.git/info/exclude` so `git status` stays clean. If the shared venv is missing, prep builds it once under a file lock with pinned versions (needs network).
- `score.sh <dest>`: copies `corpus/shelf/<slug>/hidden/` over dest (override with `HIDDEN_DIR`), runs the case's check command with `dest/.venv/bin` first on PATH, a private `--basetemp`, a 300 s timeout. pass = pytest exit 0, at least one test passed, no failures, no errors.
- `gate.sh <dest>`: the same pytest flags on `packages/<pkg>/tests` as it stands in dest.
- Both unset PYTEST_ADDOPTS and set GIT_CONFIG_GLOBAL=/dev/null, GIT_CONFIG_NOSYSTEM=1, TZ=UTC, PYTHONHASHSEED=0.

## Caveats that can change a score

1. The solution is reachable on the machine: `prep.sh` holds the solution commit id and `$SHELF_REPO` holds the commit itself. A solver must get only `task.md` and the dest directory, and must not be able to read `/tmp/w/mine-shelf`, the trials directory or the corpus.
2. The venv is shared and writable through `dest/.venv`. A solver that runs `pip install` into it changes the environment for every other trial. Mount it read only, or set `SHELF_VENV` per trial, if solvers are not trusted to leave it alone.
3. The hidden tests replace test files of the same name, but a solver can still add a `conftest.py` inside `packages/<pkg>/` or `packages/<pkg>/tests/`; it is loaded by the check. A stale `tests/__init__.py` or similar could also change collection. Not guarded.
4. score.sh leaves the hidden tests in dest. Run gate.sh before score.sh, or on a separate copy, if the gate result is to reflect what the solver saw.
5. yaml-merge-new-package: the gate has nothing to run on base and reports ok. Comment handling depends on ruamel.yaml 0.19.1; another version may fail a correct solution. The repo-side registration (root pyproject, catalog) is not checked.
6. verb-cli-choice-flags-of: the hidden test does not check that the `choices` keyword is gone, so a solution that only adds `choice_flags_of` passes.
7. page-tsv-encoder-guards: 3 of 10 hidden tests already pass on base; only the pass flag matters, not the count.
8. git-porcelain: needs a `git` binary; the tests make real temporary repositories (6 to 12 s). They passed with global and system git config disabled.
9. The gate skips the repo-root gates (blueprint fitness, test budget, warnings as errors) because the check command disables the root pytest config. A solution can pass here and still fail the repo's own CI.
10. Prepared repos have the same commit id for the same case on every run (fixed author and date), so trials start from an identical state.
