# yosefactory

Personal AI factory, **v2**. Restarted from scratch on 2026-12-03. Built: workflow runner, slots, agent adapters (Claude Code, Codex, OpenCode, Pi), loop, UI server, onboarding, Unity support. Not built: landing (off), reflection ticket filing, shelf routing/usage/tracker adoption.

- v1 (Aug 2026, `take_turn` engine) is preserved at tag `yosefactory-v1-final`; a2sdlc (Jan–Apr 2026) at `a2sdlc-final`.
- Design record: the a2kay vault, project `project/ai-factory`. Start with `decision/371` (the restart) and
  `doc/factory-v2-requirements-2026-12-03`.
- Built on the shelf (`github.com/yoselabs/shelf`), onboarded with `blueprint init`.

## The loop

`just run` (or `python -m yosefactory.feature run --repo <repo> --workflow <file>`) is the factory as one local program, in the
foreground: the loop and the UI server. Ctrl-C stops it cleanly and its runs resume at the next start; nothing is scheduled or
installed outside it. The loop takes ready tickets, runs each with `yose run` in a process of its own, wakes runs that waited
for quota, stops runs that hang, and goes on after a kill or a reboot without starting a ticket twice. `status`, `stop`
(`--drain`), `retry <ticket>`, `reset` and `add <title>` are the other verbs. Machine settings are in `<repo>/.yose/loop.toml`.
Tickets come from `<repo>/.yose/tickets.json` until shelf any-tracker's dispatch is tagged.
Start reading at `src/yosefactory/loop/supervisor.py`.
- Adding a repository: `yose onboard --repo <path or URL>`; guide in [docs/onboarding.md](docs/onboarding.md).
## Comparing workflow versions in MLflow (optional)

`yose experiment_export --repo <repo>` logs finished trials (cases under `.yose/cases`) to a local MLflow SQLite store,
`<repo>/.yose/mlflow.db`: workflow version (plan digest), model, case, pass, tokens, cost, wall time. Install with
`uv sync --extra mlflow`; view with `MLFLOW_DISABLE_TELEMETRY=1 mlflow server --backend-store-uri sqlite:///<repo>/.yose/mlflow.db`.
It is a viewer only: the winner rule stays in the factory. Everything is local, no hosted service or account.
