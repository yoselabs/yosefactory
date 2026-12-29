# Add opt-in virtualenv stripping to child_env

## Outcome and proof
Opt-in removal of the active venv from an env mapping, standalone and as `strip_venv` on scrub/scrub_current; proved by packages/child-env/tests/test_strip_venv.py.

## What and why
`VENV_NAMES`, `without_venv`, `_strip_venv`, `strip_venv` switch: packages/child-env/src/child_env/__init__.py. VIRTUAL_ENV is read from the input env, so PATH entry goes even if drop removed it; strip runs after keep/drop so it wins. CHANGELOG entry added.

## Proof
pytest packages/child-env: 67 passed
ruff check / format --check packages/child-env: clean

## Not verified
pyrefly and the full gate not run; an empty VIRTUAL_ENV is treated as unset; PATH split on os.pathsep.

## Noticed, not changed
nothing
