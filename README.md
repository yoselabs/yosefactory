# yosefactory

Personal AI factory, **v2**. Restarted from scratch on 2026-12-03; nothing is built yet.

- v1 (Aug 2026, `take_turn` engine) is preserved at tag `yosefactory-v1-final`; a2sdlc (Jan–Apr 2026) at `a2sdlc-final`.
- Design record: the a2kay vault, project `project/ai-factory`. Start with `decision/371` (the restart) and
  `doc/factory-v2-requirements-2026-12-03`.
- Built on the shelf (`github.com/yoselabs/shelf`), onboarded with `blueprint init`.

## The loop

`python -m yosefactory.loop run --repo <repo> --workflow <file>` keeps the factory busy on one machine: it takes ready tickets,
runs each with `yose run` in a process of its own, wakes runs that waited for quota, stops runs that hang, and goes on after a
kill or a reboot without starting a ticket twice. `status`, `stop` (`--drain`), `start`, `retry <ticket>`, `reset`, `add <title>`
and, on macOS, `install` / `uninstall` (a login item that launchd keeps alive) are the other verbs. Machine settings are in
`<repo>/.yose/loop.toml`. Tickets come from `<repo>/.yose/tickets.json` until shelf any-tracker's dispatch is tagged.
Start reading at `src/yosefactory/loop/supervisor.py`.
- Adding a repository: `yose onboard --repo <path or URL>`; guide in [docs/onboarding.md](docs/onboarding.md).
## Comparing workflow versions in MLflow (optional)

`yose experiment_export --repo <repo>` logs finished trials (cases under `.yose/cases`) to a local MLflow SQLite store,
`<repo>/.yose/mlflow.db`: workflow version (plan digest), model, case, pass, tokens, cost, wall time. Install with
`uv sync --extra mlflow`; view with `MLFLOW_DISABLE_TELEMETRY=1 mlflow server --backend-store-uri sqlite:///<repo>/.yose/mlflow.db`.
It is a viewer only: the winner rule stays in the factory. Everything is local, no hosted service or account.
