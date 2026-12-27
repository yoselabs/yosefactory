# Add verbs.Outcome, shared options on MCP, and App.build_cli

## Outcome and proof
- A verdict (text + exit code) reaches CLI, MCP and API: tests/test_outcome_shared.py (CLI text/exit/empty/Reply-wins, MCP structured content + schema, API route JSON).
- `shared` works on `App.server`/`build_server` (class: optional args; instance: fixed; clash refused) and `build_cli` exists: same test file.

## What and why
- `Outcome` pydantic model, exported lazily: src/verbs/_reply.py:14, __init__.py.
- CLI prints an `Outcome`'s text as is and exits with its code unless the `Reply` has one: _cli.py `_run_call`.
- MCP output schema only for verbs returning `Outcome`/`Reply[Outcome]`, else None as before: _app.py `_verdict_schema`, `_server_of`.
- Shared options on MCP: new src/verbs/_shared.py (`options`, `widen_schema`, `refuse_clash`, `bound`); wired in `_server_of`.
- `build_cli` is the sync body of `cli`, which now calls it after the registry check: _app.py.

## Proof
- `pytest --noconftest packages/verbs/tests` (root conftest needs `blueprint`, absent here; PYTHONPATH of packages/*/src): 194 passed, 1 failed (test_declare import check, an artefact of `-I` ignoring PYTHONPATH; the same import run by hand loads neither fastmcp nor starlette).
- `ruff check packages/verbs`: All checks passed. `ruff format`: unchanged.
- `mypy` on touched files: only the existing McpError error at _app.py (line untouched).

## Not verified
- The repo's `just check` / pyrefly were not run. A required shared field is sent as `None` when unsent, and then the class's own constructor decides. A verb parameter typed as the shared class is not injected on MCP. `hooks.render`/`exit_for` do not apply to an `Outcome` (printed as it is).

## Noticed, not changed
- README does not yet mention Outcome or `shared` on MCP.
