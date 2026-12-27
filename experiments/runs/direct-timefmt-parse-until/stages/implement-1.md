# Add to_epoch and parse_until to timefmt

## Outcome and proof
Text/numbers parse back to epoch seconds; proved by packages/timefmt/tests/test_parse.py (failed on import before, passes now).

## What and why
to_epoch, parse_until in packages/timefmt/src/timefmt/__init__.py (end of file), exported in __all__.

## Proof
PYTHONPATH=packages/timefmt/src pytest packages/timefmt/tests: 61 passed
ruff check / format: clean

## Not verified
pyrefly not available; to_epoch does not read numeric strings itself (only parse_until does).

## Noticed, not changed
nothing
