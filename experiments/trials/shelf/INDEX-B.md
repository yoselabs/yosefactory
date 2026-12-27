# shelf trials, set B

Nine new cases, all finished with proof. They are the nine "surplus" candidates of `corpus/shelf/INDEX.md`, now frozen as corpus cases
(`corpus/shelf/<slug>/`: case.json, hidden/, validation.txt) and wrapped in the trial harness (`trials/shelf/<slug>/`: task.md, prep.sh,
score.sh, gate.sh, proof.txt). Run 2026-12-27 on Linux x86_64, Python 3.13, shared venv `/tmp/w/venv-shelf`.

Freezing: each case failed on base + hidden tests and passed on the solution, 3 of 3 runs (validation.txt), then once more through
prep.sh/score.sh from the case directory (proof.txt). None was flaky; none was dropped.

| case | package | kind | size (src diff) | base score | solution score | gate on base | prep s | score s (base / solution) |
|---|---|---|---|---|---|---|---|---|
| any-clock-infinite-elapsed | any-clock | bug fix | tiny, 1 file +4/-2 | fail: 32 passed, 1 failed | pass: 33 passed | ok, 33 passed | 3 | 3 / 4 |
| lean-wire-public-is-empty | lean-wire | refactor with tests | tiny, 2 files +20/-5 | fail: 1 collection error | pass: 23 passed | ok, 22 passed | 1-2 | 5 / 5 |
| sqlite-store-readonly-uninitialised | sqlite-store | bug fix | tiny, 1 file +4 | fail: 15 passed, 2 failed | pass: 17 passed | ok, 55 passed | 1-3 | 14 / 1 |
| timefmt-parse-until | timefmt | feature | small, 1 file +44/-1 | fail: 1 collection error | pass: 39 passed | ok, 37 passed | 2-3 | 5 / 2 |
| child-env-strip-venv | child-env | feature | small, 1 file +43/-5 | fail: 1 collection error | pass: 12 passed | ok, 57 passed | 3 | 4 / 3 |
| any-proc-cpus | any-proc | feature (new module) | medium, 2 files +76/-1 | fail: 1 collection error | pass: 17 passed | ok, 57 passed | 3 | 4 / 2 |
| atomic-io-bytes-json-fsync | atomic-io | feature | medium, 1 file +67/-13 | fail: 2 collection errors | pass: 13 passed | ok, 9 passed (12 s) | 1-3 | 2 / 1 |
| plugin-surface-describe-directory | plugin-surface | feature (new module) | medium, 2 files +123/-1 | fail: 1 collection error | pass: 9 passed | ok, 9 passed | 1-2 | 4 / 3 |
| process-lock-wait-holder-record | process-lock | feature | large, 1 file +216/-46 | fail: 3 collection errors | pass: 17 passed | ok, 8 passed | 3 | 3 / 11 |

Times are wall seconds with all nine cases prepared and scored at the same time on 4 cores (they include about 2 s of interpreter and
pytest start under that load). Dropped: none.

## How the scripts work

The trial directory is mounted noexec here: call the scripts as `bash prep.sh ...`, not `./prep.sh`.

- `prep.sh <dest> [--at solution]`: `git archive <commit> | tar -x` from `$SHELF_REPO` (default `/tmp/w/mine-shelf`), `git init`, one
  commit with a fixed author and date; it checks that the new commit's tree hash equals the source commit's tree hash. No remote, no
  other refs. `dest/.venv` is a symlink to the shared venv (`$SHELF_VENV`, default `/tmp/w/venv-shelf`), listed in `.git/info/exclude`.
  prep does not build a venv: if the interpreter is missing it stops with the list of packages the case needs.
- `score.sh <dest>`: copies `corpus/shelf/<slug>/hidden/` over dest (override with `HIDDEN_DIR`), runs the case's check command with a
  private `--basetemp`, a 300 s timeout, `PYTEST_ADDOPTS` unset, `TZ=UTC`, `PYTHONHASHSEED=0`. pass = pytest exit 0, at least one test
  passed, no failed, no errors. It reads only dest and hidden/.
- `gate.sh <dest>`: the same pytest flags on `packages/<pkg>/tests` as it stands in dest.
- The interpreter is `$SHELF_PY`, else `$SHELF_VENV/bin/python`, else `/tmp/w/venv-shelf/bin/python`.

## Caveats that can change a score

1. **The solution is on the machine.** prep.sh holds the solution commit id and `$SHELF_REPO` holds the commit. A solver must get only
   task.md and dest, and must not be able to read `/tmp/w/mine-shelf`, `trials/` or `corpus/`.
2. **Shared, writable venv** through `dest/.venv`: a solver that installs into it changes the environment of every other trial.
3. **A solver's own conftest.py** in `packages/<pkg>/` or `packages/<pkg>/tests/` is loaded by the check; only files with the hidden
   files' names are overwritten. Not guarded.
4. **Seven of nine fail on base at import** (every case except any-clock and sqlite-store): the hidden module imports a name that does
   not exist yet, so the base result is "n errors", not a test count. A solver that misses one imported name fails the whole module the
   same way; the `Interface` section of task.md lists every such name. Without it these cases measure name guessing.
5. **Tests that replace module attributes.** `any-proc-cpus` replaces `any_proc.cpus.host_cpus`, `CGROUP_DIR`, `os.sched_getaffinity`
   and `os.cpu_count`; `atomic-io-bytes-json-fsync` replaces `os.fsync` and counts calls (exactly one per write); `sqlite-store`
   replaces `sqlite_store.store.begin_immediate`. A correct solution that binds these early (`from os import fsync`) fails. task.md
   says so in each case.
6. **process-lock pins a private name**: one hidden test reads `process_lock._REGISTRY[path].fd` (it exists on base; task.md says to
   keep it). The hidden tests also start real processes and use sleeps of 0.2 to 0.4 s with timeouts of 5 s and more: 17 passed in 9 of
   9 runs here, six of them in parallel with other cases, but a heavily loaded machine could make the 0.2 s and 0.3 s scenarios fail.
   It needs Linux `/proc` (or `/bin/ps`) to read process start times, and `sleep` on PATH.
7. **sqlite-store on a wrong solution is slow**: one hidden test waits 10 s when the reader raises instead of returning None, so a
   failing score takes about 14 s. One of its 2 failing tests is the only one that needs a second thread.
8. **atomic-io checks permission bits** (0o600, 0o640, 0o644 under a umask the test sets); it assumes a POSIX file system for the
   pytest basetemp (`mktemp -d`, so `$TMPDIR`). Its visible gate has a hypothesis test and takes about 12 s on base.
9. **timefmt** has one assertion on local time for an ISO string without offset; score.sh sets `TZ=UTC`, and the test computes its
   expectation the same way, so the zone does not matter.
10. **lean-wire-public-is-empty is close to a rename** (the private `_is_empty` becomes public); expect every workflow to pass it. It
    needs pydantic in the venv. `any-clock-infinite-elapsed` is a one-line fix. Both are useful as floor cases, not as discriminators.
11. **The check is narrower than the repo's own gate**: plain pytest on the changed test files with the root pytest config off. It does
    not judge lint, types, README, CHANGELOG, catalog or version bumps, which the real commits also did.
12. `lean-wire-public-is-empty` has the same solution commit as the base of set A's `http-fetch-breaker-never-opens`
    (`762f34e7e6`); the two cases touch different packages.
