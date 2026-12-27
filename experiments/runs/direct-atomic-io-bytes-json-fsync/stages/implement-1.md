# Add atomic_write_bytes/json and fsync, keep_mode options

## Outcome and proof
Bytes and JSON atomic writers plus fsync/keep_mode options on all three; proved by new tests in test_atomic_io.py.

## What and why
packages/atomic-io/src/atomic_io/__init__.py: atomic_write_bytes holds the tempfile dance; text and JSON delegate to it. JSON is serialised before anything is touched so TypeError leaves target and dir untouched.

## Proof
PYTHONPATH=packages/atomic-io/src .venv/bin/python -m pytest packages/atomic-io/tests -q: 14 passed
ruff check packages/atomic-io: All checks passed!

## Not verified
Type checker (pyrefly) not available; red-before-green not separately run. keep_mode on a fresh file reads the umask via os.umask (briefly not thread-safe).

## Noticed, not changed
nothing
