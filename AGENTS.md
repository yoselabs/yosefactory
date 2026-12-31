# yosefactory

Personal AI factory, v2. One user. Restarted from an empty repo on 2026-12-03; the minimal v2 runs (runner, slots, loop, adapters; see `README.md`). Landing is off; reflection prints findings but files no tickets.

## State

- **v1 is retired**, not extended: tag `yosefactory-v1-final` (Aug 2026 `take_turn` engine). Older lineage: tag `a2sdlc-final`.
  The other retired line, Task Loop, is `github.com/iorlas/iorlas-task-loop` (tag `cutoff-2026-12-03`). Read them for lessons;
  copy no code without a reason recorded in the vault.
- **Order of work** (vault `decision/371`): (1) development history organised in the vault — done 2026-12-03;
  (2) absorb external AI-factory sources into concerns, decisions, features, methods; (3) build the minimal v2.

## Design record

The a2kay vault, reached only through the a2kay MCP tools (`find`, `read`, `create`, `update`). The old K paths
(`~/Documents/Knowledge/...`, `kproj.py`, `capture.py`, `wire.py`) no longer exist.

| Read | Ref |
|---|---|
| The restart and its order | `decision/371` |
| v2 requirements and values | `doc/factory-v2-requirements-2026-12-03` |
| Lineage and state before the restart | `doc/operating-state-ai-factories-2026-12-03-before` |
| Open, blocking: work spanning this repo and shelf | `question/131` |
| Open: reflection step vs the summarizer Task Loop deleted | `question/132` |
| Lessons: yosefactory v1 and a2sdlc | `doc/yosefactory-v1-and-a2sdlc-lessons` |
| Lessons: Task Loop | `doc/task-loop-lessons` |
| The program (alias P160) | `project/ai-factory` |
| Task Loop's history and lessons | `project/task-loop` |

What to build and why is decided in the vault; how it got built is decided here. When the build contradicts a vault entity,
correct it there against its ref.

## v2 requirements the minimal design must not close off

Any OS · expensive environments (Unity) via reused prepared **slots** · a task adapter system (tracker = one adapter) ·
workflows · a reflection step at the end of every workflow run that files tickets against the factory · generic work
promoted to shelf, not kept here. Details: `doc/factory-v2-requirements-2026-12-03`.

## Stack

Python ≥3.12, uv, onboarded by shelf `blueprint` (pinned as a dev dependency). `just check` is the gate.
After a fresh clone: `mise trust --yes && mise install --locked`, `uv sync`, `prek install -c .config/pre-commit-config.yaml`.

## Writing tests

Fast check, same proof:

- Cheaper tests, not fewer checks. No assertion dropped to save time.
- No real package install in a test.
- No real git repository, full run or full render where something smaller proves the same.
- Share expensive setup. Merge duplicate cases.
- Do work once; a check must not re-read or re-analyse what an earlier step already did.
- Slow suite: measure CPU seconds per test file first, start with the biggest.

Reasons and numbers: vault `doc/ai-factory-lessons-on-writing-tests-and-keeping`.

## Communication

Drop words, keep facts. Reporting: verdict and a pointer. Asking: full context. Comments only for constraints the code
cannot show.

<!-- shelf-resolver:start -->
### The shelf — shared micro-software you consume

This project consumes **the shelf** (`github.com/yoselabs/shelf`) — shared, ownable,
contract-guaranteed software pieces, pinned in `pyproject.toml` by git tag. Reach for it before
hand-rolling substrate; adopt only if **DEEP · STABLE · WINS**; contribute back by *promotion*.

**Three things fire the loop**, not one: substrate glue you are about to write; a bug whose root
cause was a *dependency's* behaviour; and — the quiet one — a dependency that worked fine and was
merely **verbose**, where you wrote an expression and thought "why isn't this a method?". "Stop
caring about X" includes how much you must type to use X. Promote the **thing** a domain has (a type
the consumer holds), name it `any-<domain>`, never `<lib>-extra`.

**Full behaviour = the shelf loop.** Resolve it **once per session, lazily** — the first time you
consider adopting or promoting substrate, never at startup:

1. Find the local clone: `$SHELF_HOME` → `../shelf` → `~/Workspaces/shelf`.
2. If absent (greenfield), clone it once: `git clone https://github.com/yoselabs/shelf ~/Workspaces/shelf`.
3. Read `<shelf>/docs/agent-loop.md` and follow it. Load once; cache for the session.

Never hit GitHub to start a session or to write code — only to clone (once) or during an actual
adopt/promote (a lazy `git pull` at that checkpoint). Never commit a local `path=`/editable shelf
source (the guard blocks it).
<!-- shelf-resolver:end -->

## Beads

Work items live in bd (beads); run `bd prime` for commands. Bead data pushes itself: `dolt.auto-push` after each write, and the
pre-push hook runs `bd sync`, which fails the git push when beads cannot sync. Git commits and pushes only when the owner asks.
v2 beads sync to `refs/dolt/data` on origin (bd derives the remote from git origin). v1's issues are archived at `refs/archive/yosefactory-v1-beads`.
