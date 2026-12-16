# yosefactory

Personal AI factory, v2. One user. Restarted from an empty repo on 2026-12-03; nothing is built yet.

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

<!-- BEGIN OGY -->
## Knowledge base (ogy)

The requirements knowledge base is the folder `docs/kb/`: `constitution/`, `product/<area>/` and `software/<area>/`, nothing else
at its top. Each layer has the area `shared` (`product/shared/`): only the terms, actors and enums that two of its areas use live
there; everything else lives in the area that owns it. Change it only through ogy (CLI or MCP); never edit its YAML by hand.
- Run `ogy glossary` first, before reading code or writing a sentence: it prints the constitution (the principles every decision is
  judged against; cite one with `because`), then the glossary: the shared terms, then each area's (`<layer>/<area>/glossary.yml`);
  `ogy glossary <layer>/<area>` prints one area's terms with the shared ones it reads. Read both; use the words it prints. A term's
  fields are printed by `ogy kinds term`; it needs no source. A word one area uses goes in that
  area's glossary, one that two areas use in the `shared` area of their layer. `ogy status` shows where things
  stand; `ogy find <words>` searches live and removed entries (search before you propose); `ogy show <address>` reads one.
- Before you create an entry of a kind, read `ogy kinds <kind>`: what it is, its guidance (when to use it rather than its
  neighbours: an actor, a lifecycle state or an attribute) and its fields and links, with the kinds each link may name; these facts
  live only in the kind files, so read them there and never from memory. `ogy kinds --map` prints the whole ontology on one screen by its groups (why, data, flows, build, record), with its rules.
- The constitution is small and never only grows: a new principle comes as one decision whose options add it, replace a named
  principle, sharpen a named principle, or set it `null`. When two principles pull apart on a real decision, that decision cites
  both and proposes a sharper sentence for each.
- Add and change entries with ONE command, `ogy put`: one or many records, JSON or YAML, as arguments, `--file` or standard input
  (`ogy put '[{"address": "<layer>/<area>/<kind>/<id>", "says": "..."}]'`). An address that exists is changed (`"field": null` removes a
  field), a new one is added; the whole call is checked together (a decision may come with the entries its options set) and written whole
  or not at all. A record for an address that exists names `"seen": "<fingerprint>"`, the fingerprint `ogy show <address>` printed
  when you read it (a decision's covers its options and what they set); a changed entry is refused: show it again. A choice goes in with `ogy answer`, a reply to a review round with `ogy reply "<grammar line>"`;
  `ogy remove --why` always says why (a decision address, or plain words); remove only when a requirement changes,
  never to reorganise. To change an entry's area use `ogy move <address> <area>` (`<layer>/<area>` to change the layer too): the id
  and the owner's agreements stay, every address follows in the same write, and nothing is recorded (Git keeps it); never remove
  and put again.
- A newer ogy may rename or drop a field of a kind, rename a kind, or move a kind out of a fixed folder (the kind file says
  `renamed: {old: new}`, `dropped: [...]`, `was: {kind: <old>}` or `moved_from: <folder>/<file>`); `ogy check` then reports `needs-migration`. Run `ogy migrate`, never a hand
  edit: it renames and moves in one write and keeps the owner's agreements and the built lines current; a dropped field that held a
  value is printed, and that entry comes back to the owner as changed. What it moved lands in `product/shared`: `ogy move` each
  entry to the area that uses it.
- Reads see the worktree by default (`--rev .`); a gate script reads a commit with `ogy --rev HEAD check`. The flags `--repo --rev --ontology`
  go before or after the command: `ogy show <address> --rev HEAD`.
- Work goes in stages, one layer at a time: an agent writes its own layer, stops there and hands over with `ogy work <its layer>`
  (what its layer still owes) and `ogy work <next layer>` (what it leaves to the next). A row with no handler or interface yet is
  work the next layer owes, not a fault; the hazard pass never demands every dependency up front.
- Every write is checked; fix what it refuses. Run `ogy check` before you hand over: every finding is an error, there are no
  warnings. Exit codes: 0 ok, 1 findings, 2 usage, 3 refused, 4 not found.
- Every area folder holds its `area.yml` (`says`: what the area covers; `unlike`: what belongs in a neighbouring area); a put
  into a new area brings it in the same call:
  `ogy put '[{"address": "product/<area>/area/<area>", "says": "..."}]'`. The person who decides is
  `product/shared/actor/owner` and the agent is `product/shared/actor/agent`, which `ogy init` starts with; link to them, never
  make a second actor for the same person.
- Every sentence the person says (an idea, a pain, a task, a complaint, a technology change) starts as a starter card: one
  decision that heard it, whose options are its readings, written into the inbox area of its layer: `product/inbox`, always for the first
  sentence; `software/inbox` for a later one about the software alone. Never guess the area, the reason or the kind first. Search first
  (`ogy find <words>`): a decision that already asks the same question gets a new option instead. The readings are only those
  the person's words support, plus `relayed` and `task`: `pain` (what goes wrong, with the one goal that answers it), `relayed` (a result wanted with no pain
  named, or given to me: the reason not known; the heard line keeps the owner's wording), `task` (a plain task: every address `null`).
  A change to code that exists is no reading: ogy finds the code. Every option names the same addresses and gives each the
  same fields; the proposal picks one and `heard` paraphrases the sentence; what it sets is written in the same call. For
  "checkout is broken":
  `ogy put '[{"address": "product/inbox/area/inbox", "says": "Starter cards: sentences the person said, before the owner says what each one is."},
  {"address": "product/inbox/decision/checkout-broken", "because": ["unknown"], "question": "What does the sentence checkout is broken ask for?", "options": {
  "pain": {"label": "A pain to relieve, with the goal that answers it", "decided": "Checkout is broken names a pain, buyers cannot finish checkout, and the goal that relieves it.", "sets": {"product/inbox/pain/checkout-fails": {"says": "Buyers cannot finish checkout."}, "product/inbox/goal/checkout-works": {"says": "Buyers finish checkout.", "because": ["product/inbox/pain/checkout-fails"]}}},
  "relayed": {"label": "Given to me; the reason is not known", "decided": "Checkout is broken is a goal given to me; its reason is not known yet.", "sets": {"product/inbox/pain/checkout-fails": null, "product/inbox/goal/checkout-works": {"says": "Buyers finish checkout.", "because": ["unknown"]}}},
  "task": {"label": "A plain task: nothing to keep", "decided": "Checkout is broken is a plain task; the knowledge base keeps nothing of it.", "sets": {"product/inbox/pain/checkout-fails": null, "product/inbox/goal/checkout-works": null}}},
  "proposal": {"chose": "pain", "why": "The words name what goes wrong.", "heard": "Checkout is broken"}},
  {"address": "product/inbox/pain/checkout-fails", "says": "Buyers cannot finish checkout."},
  {"address": "product/inbox/goal/checkout-works", "says": "Buyers finish checkout.", "because": ["product/inbox/pain/checkout-fails"]}]'`
  A decision names one or more reasons in `because`, each a principle, a decision or a pain, and `put` refuses a new one without
  (rule software/ontology/rule/decision-names-its-reasons); a starter card that heard a sentence gives `because: ["unknown"]`, a side wait
  that stops nothing (rule software/ontology/rule/starter-card-reason): the sentence stays in `heard`, never in `because` (the quote
  itself goes in the answer's `--said`), and the reason comes later from an option that sets it.
  Every option carries its `decided` line (one line under 25 words, the question and that answer fused), and an option that
  sets a goal gives its `because` in the same option: the pain for `pain`; `["unknown"]` for `relayed` (the
  reason is owed: it waits on the side line and stops nothing; when it comes, add an option that sets it and propose that,
  never guess it). A put without them is refused. The owner answers it in `ogy review`; the answer writes or removes what
  the chosen option sets, the goal's reason with it. Last, `ogy move` the card and each entry it set to
  their area (a new area brings its `area.yml` first); the inbox then holds no entry. A detail said in passing inside an
  agreed goal (the dog is called Kolbaska) is no card: write the entry it belongs to with a decision whose options set it or
  `null` and whose proposal carries `heard`; it stops nothing.
- ogy stores no messages and no quotes. When the owner speaks, record the answer at once with a short paraphrase:
  `ogy answer <decision> <option> --seen <fingerprint> --said "<one plain line>" --where ai:<agent>/<session-id>` (`--seen`: the
  decision's fingerprint as `ogy show <decision>` or the review card printed it, the one you showed the owner; `--note` for a hedge or condition), or
  `ogy reply "<grammar line>" --said "..." --where ...` for a review round (only a person agrees; an agent's answer carries `--delegated`). Show each
  paraphrase to the owner in the read-back. A proposal that rests on what the owner said carries a paraphrase (`proposal.heard`),
  so the review reads "You said (paraphrased): .... Read as B." and one yes records the answer.
- Never answer for the owner. Only when the owner said "decide on my behalf" for a scope (an answer the person gave to a decision),
  answer with `ogy answer ... --delegated <that decision>`; `ogy dropped` lists those answers, and you list them to the
  owner at session end.
<!-- END OGY -->

<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:46cd31e7 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/core-concepts/sync-concepts.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   bd dolt push
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->

<!-- BEGIN BEADS CODEX SETUP: generated by bd setup codex -->
## Beads Issue Tracker

Use Beads (`bd`) for durable task tracking in repositories that include it. Use the `beads` skill at `.agents/skills/beads/SKILL.md` (project install) or `~/.agents/skills/beads/SKILL.md` (global install) for Beads workflow guidance, then use the `bd` CLI for issue operations.

### Quick Reference

```bash
bd ready                # Find available work
bd show <id>            # View issue details
bd update <id> --claim  # Claim work
bd close <id>           # Complete work
bd prime                # Refresh Beads context
```

### Rules

- Use `bd` for all task tracking; do not create markdown TODO lists.
- Run `bd prime` when Beads context is missing or stale. Codex 0.129.0+ can load Beads context automatically through native hooks; use `/hooks` to inspect or toggle them.
- Keep persistent project memory in Beads via `bd remember`; do not create ad hoc memory files.

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/core-concepts/sync-concepts.md for details and anti-patterns.
<!-- END BEADS CODEX SETUP -->
