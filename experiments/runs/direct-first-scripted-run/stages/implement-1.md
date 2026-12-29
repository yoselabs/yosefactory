# Add `yose run`: run a workflow in a slot and resume a dead run

## Outcome and proof
Outcome: `python -m yosefactory run ...` runs a plan and resumes after a kill. Proof: tests/test_app.py run tests, tests/test_slots.py reacquire tests.

## What and why
- src/yosefactory/app.py `run` verb and `_prepare`: compile, fetch origin main, ensure slots, journal + fence, JSON result.
- src/yosefactory/shell.py: `exec: shell` executor, small env, placeholders, 4000-char tail; `just check` goes through `verify`.
- src/yosefactory/slots.py `Pool.reacquire`: named slot, no reset, NoFreeSlotError if missing or held.
- src/yosefactory/runner.py: first attempt journals the slot name; a later attempt of the same run id reacquires it.

## Proof
- `.venv/bin/python -m pytest -q`: 29 passed
- `ruff check src tests`: All checks passed
- `pyright src tests`: 0 errors

## Not verified
Gate (`just check`) not run by me; the gate node of a shell workflow was not exercised in a test.

## Noticed, not changed
nothing
