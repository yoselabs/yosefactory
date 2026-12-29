# Load board allowed actors from .factory/config.json

## Outcome and proof
Outcome: a workspace carries its board allowlist in `.factory/config.json`; refuse-by-default loader; `main` uses it when no flag. Proof: new loader tests and loop tests.

## What and why
New `src/yosefactory/protocol/workspace_config.py` (load, loads, WorkspaceConfig, WorkspaceConfigError). `runtime/loop.py` main: flag wins, else load `<repo>/.factory/config.json`, error -> `parser.error`.

## Proof
uv run pytest -q tests/protocol tests/runtime/test_loop.py -> 187 passed
uv run ruff check src tests -> All checks passed!
uv run ty check src -> All checks passed!

## Not verified
`<repo>` read as the positional repo argument of main. Booleans rejected as version. Real GitHub adapter not exercised.

## Noticed, not changed
Pre-existing ruff-format drift in several files.
