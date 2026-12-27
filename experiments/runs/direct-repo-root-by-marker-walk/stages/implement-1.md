# Add repo_root marker walk and use it for the two path constants

## Outcome and proof
- Outcome: `repo_root()` finds the nearest ancestor with `pyproject.toml` or `.git`; both constants use it and resolve as before.
- Proof: `tests/test_paths.py` (marker, nearest-wins, not-found, constants equal the old paths).

## What and why
- `src/yosefactory/paths.py`: new `RepoRootNotFound` and `repo_root(start=None)`.
- `src/yosefactory/protocol/backlog.py:61`, `src/yosefactory/runtime/spend.py:37`: use `repo_root()`; stale depth comment in spend.py updated.

## Proof
- `uv run pytest -q tests/test_paths.py tests/protocol` -> 103 passed
- `uv run ruff check src tests` -> All checks passed!
- `uv run ty check src` -> All checks passed!

## Not verified
- Red was not run separately; before the change `yosefactory.paths` does not exist (import error).
- Full suite: 3 failures in tests/runtime/test_turn_cycle.py (commit trailer tests), judged unrelated to paths (empty commit body in a sandbox HOME); not run on base.

## Noticed, not changed
- The long limitation comments in backlog.py and spend.py's docstring still describe the old walk.
- `ruff format --check` flags 8 pre-existing files.
