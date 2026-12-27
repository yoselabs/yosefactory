# ui: factory UI cubes

Small, framework-free cubes plus a thin React + Base UI shell. Draft; the Python runner emits no events yet.

| package | job |
|--|--|
| `@yose/contract` | JSON shapes shared with the runner, and `project()`: journal entries to transcript events. Based on the runner as of PR 40 (journal `Entry(run, fingerprint(stage, version, input), value, at)`, slot lease under `__slot__`). The attempt number is inside the input digest, so attempts are counted per stage in journal order. |
| `@yose/board` | Kanban with optional swim lanes (rows = slots, a sandbox pool, a license; dropping on a row reassigns): data in, `onMove`/`onSelect` out. Drag and drop, Left/Right arrows, unknown cost shown as `$?`, over-budget card marked. |
| `@yose/transcript` | Rolling transcript of structured agent events: bounded, pinned to bottom, pause, collapsible tool output, an emoji per action (read, edit, search, test, web, git, run) and a smart ellipsis for long commands (keeps the program and the target, `⋯` shows the full text). `focus` mode folds the previous call's output to `· N lines` when the next starts, so only the live call shows output. A `subagent` event draws a collapsed nested group with status and cost; display only, nothing starts a subagent. Not a PTY; use xterm.js for an interactive shell. |
| `@yose/hold` | Owner-hold inbox: one durable question per item; answering is an intent (`onAnswer`), the item shows answered only when the runner confirms via `update()`. |
| `@yose/cost` | Cost strip: spend vs ceiling per run; unknown usage drawn as `?` and counted apart from 0; over-budget flagged. |
| `@yose/status` | Agent header: health (working / quiet / maybe stuck / waiting for you / done) judged from silence against what is in flight; command running and for how long; failures, context fill, cost always visible; `details` opens turn latency, tokens with cache ratio, compactions, session cost, and the quota left on THIS license. Exact numbers in tooltips. Unknown is `?`. |
| `@yose/shell` | React + Base UI (tabs, dialog) host. Replays a recorded journal fixture. |

Rules: cubes never depend on React or Base UI; they read the journal projection and never become a second source of truth (mutations go back through the runner as intents). CSS is driven by `--yose-*` tokens.

```
cd ui && pnpm install && pnpm typecheck && pnpm test && pnpm dev
```

The repo's `just check` gate is Python-only today. Wiring `pnpm typecheck && pnpm test` in via `check-extra` needs node and pnpm pinned in `.config/mise.toml` and `mise.lock`, so it is a follow-up rather than a change that could break the gate on a machine without them.

Known gap: the journal does not record the attempt number (it is inside the input digest), so `project()` counts attempts per stage in journal order. Exposing it from the runner would make that exact.
