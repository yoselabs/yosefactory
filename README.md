# yosefactory

Personal AI factory, **v2**. Restarted from scratch on 2026-12-03; nothing is built yet.

- v1 (Aug 2026, `take_turn` engine) is preserved at tag `yosefactory-v1-final`; a2sdlc (Jan–Apr 2026) at `a2sdlc-final`.
- Design record: the a2kay vault, project `project/ai-factory`. Start with `decision/371` (the restart) and
  `doc/factory-v2-requirements-2026-12-03`.
- Built on the shelf (`github.com/yoselabs/shelf`), onboarded with `blueprint init`.

## Comparing workflow versions in MLflow (optional)

`yose experiment_export --repo <repo>` logs finished trials (cases under `.yose/cases`) to a local MLflow SQLite store,
`<repo>/.yose/mlflow.db`: workflow version (plan digest), model, case, pass, tokens, cost, wall time. Install with
`uv sync --extra mlflow`; view with `MLFLOW_DISABLE_TELEMETRY=1 mlflow server --backend-store-uri sqlite:///<repo>/.yose/mlflow.db`.
It is a viewer only: the winner rule stays in the factory. Everything is local, no hosted service or account.
