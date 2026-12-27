# ui: factory UI cubes

Small, framework-free cubes plus a thin React + Base UI shell. Draft; the Python runner emits no events yet.

| package | job |
|--|--|
| `@yose/contract` | JSON shapes shared with the runner, and `project()`: journal entries to transcript events. Based on the runner as of PR 40 (journal `Entry(run, fingerprint(stage, version, input), value, at)`, slot lease under `__slot__`). The attempt number is inside the input digest, so attempts are counted per stage in journal order. |
| `@yose/board` | Kanban with optional swim lanes (rows = slots, a sandbox pool, a license; dropping on a row reassigns): data in, `onMove`/`onSelect` out. Drag and drop, Left/Right arrows, unknown cost shown as `$?`, over-budget card marked. |
| `@yose/transcript` | Rolling transcript of structured agent events: bounded, pinned to bottom, pause, output that keeps its first line and its live tail (`… +N lines` between), a time on every command (heavy ones stand out; ⓘ opens time, tokens, exit code and the full command; a call with an `id` gets its end time by a later event), an emoji per action (read, edit, search, test, web, git, run) and a smart ellipsis for long commands (keeps the program and the target, `⋯` shows the full text). `focus` mode folds the previous call's output to `· N lines` when the next starts, so only the live call shows output. A `subagent` event draws a collapsed nested group with status and cost; display only, nothing starts a subagent. Not a PTY; use xterm.js for an interactive shell. |
| `@yose/hold` | Owner-hold inbox: one durable question per item; answering is an intent (`onAnswer`), the item shows answered only when the runner confirms via `update()`. |
| `@yose/cost` | Cost strip: spend vs ceiling per run; unknown usage drawn as `?` and counted apart from 0; over-budget flagged. |
| `@yose/status` | Agent header in three layers: a sentence (health word, heartbeat, what it is doing and for how long, judged from silence against what is in flight) with a problems button; a quiet line (who runs it, context fill, cost, run time); and an `all numbers` list (speed, tokens, cache ratio, compactions, session cost, quota left on THIS license). The problems button shows a count; clicking lists each problem in a sentence with the failed commands behind it. Unknown is `?`. |
| `@yose/ticket` | The Work view of a ticket from the tracker: what we are doing, what is blocking it, the acceptance list with progress, links (http(s) only). Read-only. |
| `@yose/shell` | React + Base UI (tabs, dialog) host. Replays a recorded journal fixture. |

Rules: cubes never depend on React or Base UI; they read the journal projection and never become a second source of truth (mutations go back through the runner as intents). CSS is driven by `--yose-*` tokens.

```
cd ui && pnpm install && pnpm typecheck && pnpm test && pnpm dev
```

The repo's `just check` gate is Python-only today. Wiring `pnpm typecheck && pnpm test` in via `check-extra` needs node and pnpm pinned in `.config/mise.toml` and `mise.lock`, so it is a follow-up rather than a change that could break the gate on a machine without them.

Known gap: the journal does not record the attempt number (it is inside the input digest), so `project()` counts attempts per stage in journal order. Exposing it from the runner would make that exact.

## Floor, capacity and the needs-you queue

- `@yose/floor`: one row per slot (state pill, ticket, what it is doing and for how long, why it is free or waiting), a counts line, and a strip of tickets waiting for a slot. From the task-loop dashboard's slot card; its "rooms", per-slot widgets and a pause sign for stuck are left out.
- `@yose/capacity`: one row per license, worst first. Ring with the amount left, 5-hour bar with a hatched forecast to the reset, week bar, forecast in words, slots and tickets on the lane. Numbers older than an hour are greyed and say how old. From the task-loop lane view.
- Needs you: the hold inbox, now fed by `needsYou()` in the contract (stuck runs, failed gates, then open questions). One place to look; the shell shows a count on every tab.

## Watching a real run

The runner writes its journal to `.yose/journal.sqlite` (columns run, stage, version, input, value, at; checked against main after the runner PRs landed). Export one run and load it in the shell (Execution tab, "load a real journal…"):

    python ui/tools/export_journal.py .yose/journal.sqlite [run-id] > journal.json

Only what the journal holds is shown: stages with their attempt number counted in order, ok/failed and output. Command-level lines, timings and cost are not journaled, so they stay empty until the runner records them.

## Following a run live

    pnpm --dir ui follow <repo | events-file> [run-id] [--quiet 60] [--stuck 180]

Opens the UI on `.yose/events/<run>.jsonl` (written by the runner, yosefactory PR 44) and follows it as it grows: commands with time and result, tokens, cost, model. Anything the file does not report (context window, compactions) shows as `?`, never 0. Silence turns the run quiet after `--quiet` seconds and "maybe stuck" after `--stuck`; a command in flight gets more patience.

`ui/tools/fake_run.py` writes a fake run with a silent stretch, and `node ui/tools/check_follow.cjs` (needs Playwright) follows it in a browser and prints the states seen: working, quiet, stuck, working.

## Landing, plans, stages, compare, controls

- `@yose/landing`: merge queue, held for approval (Approve / Keep held), sent back with reason, landed with Undo (draft PR 46 as the model). Intents only.
- `@yose/stages`: the workflow's stages as chips above the drawer tabs, with the proof stage (fails before, passes after) and a filter of the execution list; `runPlace` is the direct/sandbox badge (PR 47, PR 48).
- `@yose/compare`: one ticket, two workflow trials side by side with a shared scale, what differed, and a suggested winner (PR 42).
- Waiting for quota (`QuotaWait`, `waitText`) and plans in policy order on the capacity view (PR 45).
- Contract: `summary()` (one line: attempt, last failure, now), `seenStore()` and `unseen()` (the "new since you last looked" dot and divider), `RunControl` (stop, park, resume, retry, steer: intents only; the server carries them, the runner does not take them yet).
- The header shows the factory's sign of life on every tab. In the demo its event stream is simulated.

## Live from the local server

Served by the local server (yosefactory PR 51, `python -m yosefactory.serve <repo> --ui ui/apps/shell/dist`), the shell asks `api/state`, follows `api/stream`, reads each run's events from `api/runs/<run>/events` and sends stop, retry and answers as intents (`api/intents`, with the session token). Anywhere else (the hosted preview, `pnpm dev`) there is no server, so the sample data stays. In live mode the stage stepper, the demo clock and compare/landing stay on sample data until the server has them.

## One balanced set of views (Briefing, Floor, Trials)

Design: `ui-cubes/balanced-ui-design.md`. The shell has three views and the drawer. **Briefing** (`@yose/briefing`): the one-sentence state, Needs you (facts only, acted on in place), Looks off (suspicions ranked, three buttons each), Moving (every active ticket as one line with its position track and burn meter), landed and plans. **Floor** (`@yose/timeline`): slots as rows on a time axis, usual-time outline, waits drawn differently from work. **Trials**: Compare. The shared ticket line is `runLine` (`@yose/briefing`); hovering it shows where the ticket is, which replaces the Kanban board (the board cube stays in the repo, unmounted). Model and sample day: `packages/contract/src/briefing.ts`, `packages/briefing/src/fixture.ts`. From a server the shell uses `runLines` and `warnings` in the snapshot when present, and otherwise builds a plain day from the cards. Warnings from the warnings thread (`code, level, run, node, at, title, detail, observed, expected, unit`) are converted in `live.ts`.

## One command

`just run` starts the loop and the UI server together; open http://127.0.0.1:8765/. The server serves the committed single-file build in `ui/built/index.html`, so no node is needed to run it. After changing the UI, rebuild with `python ui/tools/build_single.py` and commit the result. Served by the server, the shell shows only what it reports (no sample data, and only the actions the server takes: answer, approve, stop, retry, dismiss, confirm).
