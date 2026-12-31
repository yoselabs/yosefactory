# rendered by `blueprint gate render` sha256=417c3df5d0bf2a19: never edit
# Rendered by `blueprint gate render` -- never edit this file; `blueprint gate render` rewrites it and `just render` fails on any difference.
# The base of this repo's gate. The repo's own `justfile` imports it and owns everything else: `check-extra` is the extension point
# for one more step, and `[tool.blueprint.gate]` in pyproject.toml holds its paths and extra steps. A recipe of the same name replaces one here only
# through a declared override (gate.recipe-shadowing).
#
# No backticks anywhere: `just --dry-run` evaluates them, and blueprint's gate.one-command dry-runs `check`.

set minimum-version := '1.58.0'

set script-interpreter := ['bash', '-euo', 'pipefail']

unexport GIT_DIR
unexport GIT_WORK_TREE
unexport GIT_INDEX_FILE
unexport GIT_PREFIX
unexport GIT_COMMON_DIR
unexport GIT_OBJECT_DIRECTORY
unexport GIT_ALTERNATE_OBJECT_DIRECTORIES
unexport GIT_NAMESPACE
unexport GIT_IMPLICIT_WORK_TREE

# The gate: every step at once (`steps`), one timing line, a warning for a step over its budget. A green run records the tree it
# checked (gate-runner), so the pre-push hook does not run it again on that tree.
[group('gate')]
check: gate-start beads-lint (steps "blueprint" "secrets" "lint-changed" "typecheck" "deps" "test" "stdlib-shadow" "dep-audit" "arch" "scripts" "size") check-extra
    uv run python -m gate_runner passed --gate check

# Extension point: a repo defines `check-extra` in its own justfile to run one more thing in the gate (after the steps, before the record).
[private]
check-extra:
    @:

# Notes the working tree as the gate starts, for `check` to record when it passes.
[private]
gate-start: gate-lower
    uv run python -m gate_runner start

[private]
gate-lower:
    uv run blueprint gate lower --repo .

# Every bead still to be started (open or blocked) carries its acceptance criteria. bd's database lives in this clone.
[group('gate')]
[script]
beads-lint:
    [ -d .beads ] || exit 0
    command -v bd >/dev/null || { echo "beads-lint: bd is not installed -- run just tools" >&2; exit 2; }
    # A clone with no (or an uninitialized) database lints 0 beads and exits 0; that is no pass.
    if ! BD_DISABLE_METRICS=1 bd list --limit 1 --json >/dev/null 2>&1; then
        echo "beads-lint: bd's database does not answer in this clone -- run sh .config/blueprint/workspace-init (mise trust is the owner's yes; it then runs bd bootstrap and chmod 700 .beads)" >&2
        exit 1
    fi
    rc=0
    for status in open blocked; do BD_DISABLE_METRICS=1 bd --readonly lint --status "$status" || rc=1; done
    exit "$rc"

# What an agent runs before it reports a branch: the gate's quick steps (blueprint, lint-changed, arch, size, stdlib-shadow, scripts, typecheck) at once, so a rule only the gate shows lands in
# about a minute instead of after the long test step. The same recipes the gate runs, no copy of any check; a pass is recorded like the gate's
# own, so `check` does not run that step again on the same inputs. No gate slot: it is cheap, and a queue behind running gates defeats it.
[group('gate')]
preflight: gate-lower
    uv run python -m gate_runner steps --gate-slots 0 --runner {{ just_executable() }} "blueprint" "lint-changed" "arch" "size" "stdlib-shadow" "scripts" "typecheck"

# Runs the gate's steps at once (`gate-runner steps`): each into its own log, then one timing line and the log of every step that
# failed. Each name is a recipe, so the gate graph still reads the edges. Budgets, in seconds: GATE_STEP_BUDGET (default 60) per
# step, GATE_BUDGET (default 180) for the whole gate.
[private]
steps +names:
    uv run python -m gate_runner steps --runner {{ just_executable() }} --test-step test --static-step lint-changed --static-step typecheck {{ names }}

# The blueprint's gate step, one process: the commit guard (HEAD), the linter preset, the render check, then every per-commit
# checkpoint, one line per one that is not passing. `guard`, `preset` and `render` below are the same checks one at a time.
[group('gate')]
blueprint:
    uv run blueprint gate blueprint --repo .

# Secrets in the code this branch changed: gitleaks (pinned in .config/mise.toml) over the commits since the upstream merge-base plus the staged,
# unstaged and untracked work. The commit hook scans only the index and a hook can be skipped; this is the enforcement.
[group('gate')]
secrets:
    uv run python -m blueprint.secret_scan range

# The commit guard as a gate, not only a hook: a hook is per-clone and silently disabled by anything that claims core.hooksPath.
# Reads HEAD (an uncommitted local override is the supported co-development workflow). Exit 2 means it could not run: never a pass.
[group('gate')]
guard:
    uv run blueprint gate guard --committed

# The linter preset: fails on a difference from the blueprint's snapshot that the repo has not declared in [tool.shelf-preset].
[group('gate')]
preset:
    uv run blueprint gate preset --repo .

# This base and the stack parts equal what `blueprint gate render` writes now, and the justfile imports them.
[group('gate')]
render:
    uv run blueprint gate render --repo . --check

# What this machine has against what the repo pins: the version of every pinned tool, then one line per missing piece. One short command in place of probing
# PATH tool by tool (shelf-49i). Exit 1 when anything is missing; the fix for a missing pin is `just tools`.
[group('gate')]
[script]
doctor:
    set +e
    rc=0
    for cmd in git just uv mise; do command -v "$cmd" >/dev/null || { echo "missing: $cmd is not on PATH"; rc=1; }; done
    command -v mise >/dev/null || exit 1
    export MISE_IGNORED_CONFIG_PATHS="$HOME/.config/mise" MISE_SYSTEM_CONFIG_FILE=/nonexistent/mise/config.toml
    mise ls --current
    missing=$(mise ls --missing)
    [ -z "$missing" ] || { echo "missing pinned tools (run just tools):"; echo "$missing"; rc=1; }
    exit "$rc"

# The pinned tools (.config/mise.toml, locked by .config/mise.lock). The user's and the machine's configs are left out: their unlocked tools would make `--locked` refuse.
tools:
    mise trust --yes .
    MISE_IGNORED_CONFIG_PATHS="$HOME/.config/mise" MISE_SYSTEM_CONFIG_FILE=/nonexistent/mise/config.toml mise install --locked

# The beads backlog as a live local web page (blueprint's tasks board): just tasks starts it once and opens the browser, just tasks-stop stops it.
# The board binds its own port: a number stable per worktree path, or the next free one when taken (never a fixed one), so worktrees do not collide.
# Needs bd on PATH; a worktree reaches the main checkout's database through BEADS_DIR. Pid in .cache/tasks-board.pid, url in .cache/tasks-board.url, log in .cache/tasks-board.log.
[group('tasks')]
[script]
tasks:
    mkdir -p .cache
    if [ -f .cache/tasks-board.pid ] && kill -0 "$(cat .cache/tasks-board.pid)" 2>/dev/null; then
        echo "tasks board already running"
    else
        rm -f .cache/tasks-board.url
        nohup uv run python -I -m blueprint.tasks_board > .cache/tasks-board.log 2>&1 &
        for _ in $(seq 1 100); do [ -s .cache/tasks-board.url ] && break; sleep 0.1; done
    fi
    [ -s .cache/tasks-board.url ] || { echo "tasks board did not start, see .cache/tasks-board.log"; exit 1; }
    url="$(cat .cache/tasks-board.url)"
    echo "$url"
    open "$url" 2>/dev/null || xdg-open "$url" 2>/dev/null || true

# Stops the tasks board that tasks started in this worktree.
[group('tasks')]
[script]
tasks-stop:
    if [ -f .cache/tasks-board.pid ]; then kill "$(cat .cache/tasks-board.pid)" 2>/dev/null || true; rm -f .cache/tasks-board.pid .cache/tasks-board.url; echo stopped; else echo "not running"; fi
