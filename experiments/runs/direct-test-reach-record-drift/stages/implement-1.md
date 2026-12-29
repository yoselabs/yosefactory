# Record and compare the source files each test file reaches

## Outcome and proof
Wanted: per-test-file reach, recorded, saved, drift-checked, with a CLI. Proof: packages/test-reach/tests/test_record_drift.py.

## What and why
New src/test_reach/record.py (to_file_map, record, drift, Growth, save, load), __main__.py (CLI), exports in __init__.py.

## Proof
pytest packages/test-reach/tests: 11 passed; ruff check/format clean

## Not verified
Tests are discovered by parsing the file (test* functions, test* methods of Test* classes), so parametrized ids are not measured. pyrefly not run.

## Noticed, not changed
nothing
