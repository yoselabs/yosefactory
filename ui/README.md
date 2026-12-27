# ui: factory UI cubes

Small, framework-free cubes plus a thin React + Base UI shell. Draft; the Python runner emits no events yet.

| package | job |
|--|--|
| `@yose/contract` | JSON shapes shared with the runner, and `project()`: journal entries to transcript events. Based on the runner as of PR 40 (journal `Entry(run, fingerprint(stage, version, input), value, at)`, slot lease under `__slot__`). The attempt number is inside the input digest, so attempts are counted per stage in journal order. |
| `@yose/board` | Kanban: data in, `onMove`/`onSelect` out. Drag and drop, Left/Right arrows, unknown cost shown as `$?`, over-budget card marked. |
| `@yose/transcript` | Rolling transcript of structured agent events: bounded, pinned to bottom, pause, collapsible tool output. Not a PTY; use xterm.js for an interactive shell. |
| `@yose/shell` | React + Base UI (tabs, dialog) host. Replays a recorded journal fixture. |

Rules: cubes never depend on React or Base UI; they read the journal projection and never become a second source of truth (mutations go back through the runner as intents). CSS is driven by `--yose-*` tokens.

```
cd ui && pnpm install && pnpm typecheck && pnpm test && pnpm dev
```

The repo's `just check` gate is Python-only today; wiring `pnpm typecheck && pnpm test` into it is a follow-up.
