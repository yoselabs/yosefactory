# Trial harness: yoselabs/yosefactory

Six cases, each with task.md, prep.sh, score.sh, gate.sh and proof.txt (real output). All six are finished; none dropped.

The project mount does not allow executing files, so call the scripts through bash: `bash prep.sh <dest>`, `bash score.sh <dest>`, `bash gate.sh <dest>`.

| slug | codebase | base + hidden (score) | solution (score) | prep | score | gate on base |
|---|---|---|---|---|---|---|
| falsified-is-terminal | v1 | pass:false, 39 passed 9 failed | pass:true, 48 passed | 2 s | 2 s | ok, 188 passed, 9 s |
| repo-root-by-marker-walk | v1 | pass:false, collection error | pass:true, 5 passed | 1 s | 1.5 s | ok, 269 passed, 76 s |
| trace-paths-explicit-workspace-root | v1 | pass:false, 20 passed 3 failed | pass:true, 23 passed | 1 s | 2 s | ok, 105 passed, 9 s |
| seven-runtime-defects | v2 | pass:false, 14 passed 8 failed | pass:true, 22 passed | 1 s | 6-8 s | ok, 30 passed, 17 s |
| slot-bootstrap (new) | v2 | pass:false, collection error | pass:true, 3 passed | 1 s | 3 s | ok, 8 passed, 5 s |
| workspace-config-loader (new) | v1 | pass:false, collection error | pass:true, 14 passed | 1.5 s | 1.5 s | ok, 177 passed, 27 s |

Times are with a warm uv cache on this machine.

## How the scripts work

- prep.sh takes the tree with `git archive` from `/tmp/w/mine-yosefactory` (override with `YOSEFACTORY_SRC=<clone>`), makes one commit "base" on branch main with fixed author and date, then runs `uv sync --frozen` into `<dest>/.venv`. One venv per copy; the project is installed editable from that copy. `.venv/` is ignored by the repo's own .gitignore, so the tree is clean after prep.
- score.sh copies `corpus/yosefactory/<slug>/hidden/` over the copy (found relative to the script; override with `HIDDEN_DIR`), then runs the case's check command with `--basetemp` in a fresh `/tmp/score-*` dir and a 300 s timeout.
- gate.sh runs the existing tests of the touched area as they are in the copy.

## What can change a score

- Environment: prep needs the uv cache to be warm or the network to be up. The v2 cases (seven-runtime-defects, slot-bootstrap) install shelf packages from git tags of github.com/yoselabs/shelf. `/tmp/bin/uv` (uv 0.14) must exist. score.sh and gate.sh call `uv run --frozen`, which re-syncs the venv when a solver changed pyproject.toml or uv.lock; that needs cache or network too.
- Order: score.sh overwrites test files in the copy. Run gate.sh before score.sh; after score.sh the gate would also run the hidden tests.
- A timeout, a crash or a broken environment is reported as pass:false with errors:1; read `tail` to tell it from a wrong solution.
- repo-root-by-marker-walk: the hidden test that monkeypatched `Path.exists` was rewritten (corpus `hidden-test-change.diff`, re-validated three times). It now needs the pytest temp dir not to sit below a `pyproject.toml` or `.git`; score.sh puts it under /tmp, which has none here. If /tmp or / ever gets such a file, that test fails for every solution and says so in its message. proof.txt shows a correct solution that probes with `os.path` passing.
- repo-root-by-marker-walk gate: three tests of tests/runtime/test_turn_cycle.py are deselected because they fail on the untouched base in this environment (they expect a commit trailer this machine does not produce). The gate takes 76 s.
- trace-paths-explicit-workspace-root gate: `test_a_path_inside_the_workspace_mount_prints_repo_relative` is deselected because it fails on the untouched base unless the checkout sits at /data/workspace; the hidden tests replace it.
- New-module cases (repo-root-by-marker-walk, slot-bootstrap, workspace-config-loader) fail at import on the base, so a solver that picks other module or function names scores 0 passed with errors:1. task.md has an Interface section with the names.
- Parts of a solution no hidden test checks: the `yose run` budget flag (seven-runtime-defects), the call-site change in runtime/loop.py (workspace-config-loader), the default subprocess runner and where the "ready" record is kept (slot-bootstrap), the spec text (falsified-is-terminal).
- falsified-is-terminal is a two-line source change; partial credit means little.
- workspace-config-loader and slot-bootstrap tickets quote error-message fragments, constant values and signatures, because the hidden tests match on them.
- seven-runtime-defects and slot-bootstrap tests run real git in temp dirs; six copies scored at once gave the same results (proof.txt of seven-runtime-defects).
