# Add slot bootstrap and wanted slot count

## Outcome and proof
Outcome: bootstrap a leased slot once per state of its inputs; read the slot count from the repo. Proof: tests/test_bootstrap.py.

## What and why
New src/yosefactory/bootstrap.py: `prepare` (stamp of input hashes in `<slot>/.yose/bootstrap.json`, written only on success), `BootstrapError`, `wanted_slots`.

## Proof
pytest tests -q: all passed; ruff check src tests: clean; pyrefly check: 0 errors

## Not verified
Real subprocess default and real `just` not exercised. Missing input file counts as its own state. A missing `just` binary in wanted_slots gives 1.

## Noticed, not changed
nothing
