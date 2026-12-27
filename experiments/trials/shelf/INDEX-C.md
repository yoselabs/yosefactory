# shelf trials, set C (harder cases, packages a-m, blueprint excluded)

Four new cases, all finished with proof (`proof.txt` in each trial directory). Run 2026-12-27 on Linux x86_64, shared venv
`/tmp/w/venv-shelf` (not changed: nothing was installed). Each case is frozen in `corpus/shelf/<slug>/` (case.json, hidden/,
validation.txt: fail on base, pass on solution, 3 of 3 runs) and wrapped in `trials/shelf/<slug>/` (task.md, prep.sh, score.sh, gate.sh).

| case | package | kind | source diff | base score | solution score | gate on base | prep s | score s |
|---|---|---|---|---|---|---|---|---|
| layered-config-extends-load-file | layered-config | feature | 2 files +121/-12 | fail: 1 collection error | pass: 10 passed | ok, 20 passed | 1-2 | 1 |
| any-lease-pacer-penalize | any-lease | feature | 2 files +98/-7 | fail: 1 collection error | pass: 17 passed | ok, 54 passed (5 s) | 1 | 1 |
| any-yaml-escaped-blocks-and-keys | any-yaml | bug fix | 5 files +110/-13 | fail: 112 passed, 45 failed | pass: 157 passed | ok, 111 passed | 1-2 | 2-3 |
| any-gate-python-subfolder-tests-and-audits | any-gate-python | bug fix / feature | 3 files +123/-14 | fail: 77 passed, 8 failed | pass: 85 passed | ok, 90 passed, 1 deselected (25 s) | 1 | 2-4 |

Times are wall seconds with the four cases prepared and scored at the same time.

Expected difficulty: any-yaml is the hardest (ruamel.yaml emitter and representer internals, byte-exact output, surrogate behaviour that
must stay as plain ruamel); any-gate-python needs reading three modules and AST work; layered-config and any-lease are medium (new
behaviour threaded through existing code, exact refusal texts and lock/file discipline).

## Scripts

Same scripts as set A (copied from `http-fetch-breaker-never-opens`, header variables changed). Call them as `bash prep.sh ...` (the
directory is mounted noexec). Differences:
- prep.sh never builds the venv: if `$SHELF_VENV/bin/python` is missing it stops with exit 4.
- `PYPATH_REL` lists the package under test and the sibling packages it imports; all are taken from dest, so a solver's edits to a
  sibling package also take effect.
- any-gate-python gate.sh deselects one test (`test_pytest_stages.py::test_workers_run_the_parallel_stage_across_processes`): it needs
  pytest-xdist, which the shared venv does not have. The hidden check does not run that file.

## Caveats that can change a score

1. The solution is on the machine: prep.sh holds the solution commit id and `/tmp/w/mine-shelf` holds the commit. A solver must see only
   task.md and dest.
2. Two cases (layered-config, any-lease) fail on base with a collection error, so the score is all or nothing: one missing name
   (`ConfigLayers(extends=...)`, `PaceStatus`) fails every test. The names are in the Interface section of task.md.
3. Exact strings are checked. layered-config: `cycle: a -> b -> a` at the end of the detail, `too deep`, chains joined by ` -> `, paths
   built as `file.parent / entry` without resolving. any-yaml: exact text of `append_item` output. any-gate-python: `no-effect` prefix
   and `walks the repo`. All are stated in task.md; a solver that words them differently fails.
4. any-yaml: 112 of 157 hidden tests pass on base; only the pass flag matters. The file includes hypothesis property tests (green 3 of 3
   on the solution, no flake seen; `-p no:cacheprovider` and `-c /dev/null` do not disable the hypothesis example database, which is
   written to `dest/.hypothesis`). Results depend on ruamel.yaml 0.19.1.
5. any-lease: one hidden test starts a child interpreter that imports `any_lease` through the inherited PYTHONPATH; uses `fcntl.flock`
   (Linux/macOS only).
6. any-gate-python: 77 of 85 hidden tests pass on base. Some tests run `git` in temporary repositories. The gate needs about 25 s.
7. As in sets A and B: the shared venv is writable through `dest/.venv`; a solver-added `conftest.py` inside the package is loaded by
   the check; score.sh leaves the hidden tests in dest (run gate.sh first or on a copy); the repo-root gates (fitness, budget, warnings
   as errors) are not part of the check.
8. Solution commits also change README/CHANGELOG/catalog/version files; none of that is checked.

## Dropped or not done (only 4 of the allowed 6 were frozen in the time limit)

- beads-client `3afd60d889` (truthful task reads, 6 source files +148/-15): validates (base 1 collection error, solution 85 passed) but
  the ticket needs a long interface (a protocol, a fake, a shared contract function); not written up. Good next candidate.
- any-dev `f84cb5224c` (restart_on): the commit's tests cover only the spec field (8 test lines), too weak for the change.
- any-gate `2e1c3dd823`, `8887db9aff`, gate-runner `2a1cb78fa2`: their tests fail on the solution tree in this environment.
- async-scope `e2e666b6da`: needs uvicorn and sse-starlette, and IPv6, which this machine lacks.
- any-agent `770847f657`: tests pass on base (no signal).
- Validated but not written up (fail on base, pass on solution, one run each): any-agent `14bb4512c3`, `28f94d857f`, `d1e7f34255`,
  `704e7a194c`; any-gate `c4f5b38097`, `9866fbef66`; any-gate-python `45a1480eff`; any-yaml `d4ee32644e`. Scratch with their trees and
  logs: `/tmp/h-c/val/<sha10>/`.
