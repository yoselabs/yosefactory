# Benchmark cases mined from yoselabs/yosefactory

Nine cases (seven original, two added later from the spares), each a past commit C with parent P. The check for every case: take P, copy in only the test files from C (`hidden/`), run `check_command`; it fails on P and passes on C. Each was run for real with the commit's own `uv.lock` (`uv sync --frozen`, uv 0.14, Python 3.12, Linux). Each fail-then-pass was seen twice (one exploratory run, one recorded run in `validation.txt`); the results agreed. No model calls, no network at test time.

Size is the whole commit (files, +added, -removed); "source" is the part under `src/` that a solver has to write.

| slug | kind | size class | commit size | source only | base P | solution C | on P + hidden tests | on C |
|---|---|---|---|---|---|---|---|---|
| verify-green-needs-exit-zero | bug fix | tiny | 2 files, +31 -5 | 1 file, +10 -5 | 4d5d04f | b7d10e7 | 2 failed, 5 passed | 7 passed |
| falsified-is-terminal | feature (protocol rule) | tiny | 5 files, +69 -6 | 1 file, +2 -2 | 7729e9b | b804b9a | 9 failed, 39 passed | 48 passed |
| repo-root-by-marker-walk | refactor (path resolution) | small | 4 files, +88 -16 | 3 files, +44 -16 | 6f4d8a9 | 38a0d2a | collection error, 0 run | 5 passed |
| trace-paths-explicit-workspace-root | bug fix | small | 6 files, +86 -22 | 4 files, +40 -22 | 83b38c8 | 6913beb | 3 failed, 20 passed | 23 passed |
| isolate-case-trials | refactor (signature and behaviour) | small | 2 files, +73 -29 | 1 file, +44 -14 | a28f9f9 | 1229b5f | 3 failed, 1 passed | 4 passed |
| seven-runtime-defects | bug fix (seven defects) | medium | 9 files, +220 -21 | 5 files, +57 -17 | 4ed617d | 4d5d04f | 8 failed, 14 passed | 22 passed |
| plan-runner | feature (new module) | large | 2 files, +325 -0 | 1 file, +143 -0 | ded3ecc | 1867684 | collection error, 0 run | 7 passed |
| slot-bootstrap | feature (new module) | small | 2 files, +132 -0 | 1 file, +68 -0 | eda0c2a | 71c7eca | collection error, 0 run | 3 passed |
| workspace-config-loader | feature (new module plus one call site) | medium | 3 files, +190 -6 | 2 files, +102 -6 | 8e58ba8 | 77fd874 | collection error, 0 run | 14 passed |

Two codebases are mixed on purpose. `falsified-is-terminal`, `repo-root-by-marker-walk` and `trace-paths-explicit-workspace-root` come from yosefactory v1 (August 2026, before the restart commit e2985de; dependencies from PyPI). The other four come from v2 (December 2026; dependencies are shelf packages pinned by git tag, so the first `uv sync` needs network or a warm uv cache).

## Things to know before using these

- Two cases (`repo-root-by-marker-walk`, `plan-runner`) add a module, so on P the hidden test fails at import, not test by test. The ticket therefore names the module and its public names; a solver that picks other names fails.
- `repo-root-by-marker-walk`: one hidden test used to monkeypatch `Path.exists`, so a correct solution that probed markers another way failed it. That test was rewritten on 2026-12-27 (`hidden-test-change.diff` in the case folder) and the case re-validated three times; the test now needs a pytest temp dir with no `pyproject.toml` or `.git` above it.
- `slot-bootstrap` (v2) and `workspace-config-loader` (v1) were added on 2026-12-27 from the spares list, each validated three times on fresh copies. `workspace-config-loader`: no hidden test covers its call-site change in `runtime/loop.py`.
- `seven-runtime-defects`: the ticket is seven short items, longer than the 2-6 sentence target. The `yose run` budget flag is in the solution but no hidden test checks it.
- `falsified-is-terminal`: the source change is two lines; partial credit is not meaningful.
- Every ticket was written by reading the commit and its tests, not taken from a real ticket. They state required names and messages where the hidden tests depend on them (`exit <code>`, `workspace_root`, `--max-budget-usd`).
- No case with kind "config/tooling" exists: every tooling commit in the history (blueprint version moves, MCP config) has no tests.

## Validated but left out (spares)

These passed the same fail-then-pass check once, but were not written into the corpus, to stay at seven and keep variety.

| commit | what | result on P + hidden / on C | why left out |
|---|---|---|---|
| 0de3b7e | refuse a gate result when the tree changed during the run (tiny, +31 -1) | 1 failed, 7 passed / 8 passed | same file and shape as verify-green-needs-exit-zero |
| 0051cb4 | `yose case capture` / `yose case run` (medium, +166 -16) | 1 failed, 4 passed / 5 passed | only one hidden test proves a 166-line change |

## Rejected after trying

| commit | what | reason |
|---|---|---|
| 948253d | fix four trace-line defects (v1) | its own test `test_a_path_inside_the_workspace_mount_prints_repo_relative` fails on C itself (1 failed, 20 passed) unless the checkout sits at /data/workspace. The next commit, 6913beb, fixes exactly that and is a case here. |

## Not attempted

- 4ed617d, 133b544, cd069ac, eda0c2a, bd14e14 (v2): each changes `pyproject.toml` and `uv.lock` together with the code, so P's environment lacks the packages the hidden tests import; the check would measure dependency setup, not the change.
- a28f9f9 (v2, re-runnable cases): not run: isolate-case-trials already covers the same module, and the commit also edits bootstrap.py.
- 48c8921 (v2, verification step, new module): not run; verify-green-needs-exit-zero covers the module.
- v1 commits that touch docker, live receipts, the `gh` board adapter or the turn loop (fcfeff1, 050c8df, d4fe3ec, a294d61, 5bcccbe, 867f8d2, cf6b9be, 112a6b5 and similar): not run; most ship large openspec documents beside the code and several need docker, gh or a live agent.
- The a2sdlc era (April 2026, `packages/engine`, about 200 commits with tests, removed in 93b3bac): not run; a third codebase with its own older dependencies and recorded GitHub cassettes.
- Merge commits, `turn(...)`, `queue:`, `board(...)`, `claim(...)` commits: state or merges only, no tests.
