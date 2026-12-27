# Open SqliteResource through an sqlite-store Schema, with transactions

## Outcome and proof
Outcome: schema open/read-only open, transaction(), fetch helpers, cas_update on SqliteResource. Proof: packages/sqlite-resource/tests/test_schema_transactions.py (12 tests).

## What and why
packages/sqlite-resource/src/sqlite_resource/__init__.py: schema/busy_ms args, read_only(), _connect_schema (open_rw/open_ro run in the aiosqlite worker thread via its connector), transaction(), fetchone/fetchall, cas_update. pyproject depends on sqlite-store.

## Proof
pytest packages/sqlite-resource/tests (run with --noconftest, root conftest needs a missing module): 25 passed. ruff check/format clean.

## Not verified
Whole gate; mypy reports sqlite_store as untyped in my private invocation. cas_update uses aiosqlite's private _execute/_conn and a scratch in-memory connection to reuse sqlite-store's own refusal messages outside a transaction.

## Noticed, not changed
nothing
