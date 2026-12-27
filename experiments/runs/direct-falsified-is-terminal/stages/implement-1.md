# Make falsified a terminal item state

## Outcome and proof
Outcome: `falsified` is terminal (`item.terminal` true, non-terminal-only events refused, `note` accepted, board thread closed with resolution `falsified`, spec in step). Proof: new tests in tests/protocol/test_backlog_fold.py and tests/board/test_projection.py failed before the change and pass after.

## What and why
- src/yosefactory/protocol/backlog.py:38 adds `falsified` to `TERMINAL`; the fold and `board/projection.py` already key off it.
- openspec/specs/backlog-item-format/spec.md:61,198 and backlog/README.md:22 updated.
- tests/protocol/test_backlog_round_trip.py: fixture assertion `terminal is False` flipped to True (asserted the old behaviour).

## Proof
- `uv run pytest -q tests/protocol tests/board -m "not boardlive"`: passes

## Not verified
Full suite: 3 turn_cycle trailer tests and claude-integration tests fail/err on base too (environment claude version). `ruff format --check` reports pre-existing unformatted files.

## Noticed, not changed
turn.py `should_plan` docstring still says falsified has "no route back" (still true).
