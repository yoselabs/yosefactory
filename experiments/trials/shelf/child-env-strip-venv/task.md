# child-env: task

Repository: `shelf` (a monorepo of small Python packages). The package is in `packages/child-env/` (source in `packages/child-env/src`, tests in `packages/child-env/tests`).

A child process started from inside a Python virtualenv inherits it: `VIRTUAL_ENV` and friends, and the venv's `bin` folder at the front of `PATH`, so the child's `python` is ours. Give `child_env` an opt-in way to strip the active virtualenv from an environment mapping. It removes the variables a virtualenv or its launcher sets (`VIRTUAL_ENV`, `VIRTUAL_ENV_PROMPT`, `PYTHONHOME`, `__PYVENV_LAUNCHER__`, `PYTHONEXECUTABLE`) and, when `VIRTUAL_ENV` is set, the one `PATH` entry that is exactly `$VIRTUAL_ENV/bin`; every other entry (including `.../bin2`, `.../bin/` and other venvs) stays, in order. Without `VIRTUAL_ENV` the `PATH` is left alone, a missing `PATH` is fine, other variables such as `PYTHONPATH` are untouched, and the input mapping is never mutated. It is available on its own and as a switch on `scrub` / `scrub_current`, off by default (the default result is unchanged). With the switch on, the strip wins over `keep`, and the `PATH` entry is still removed when `drop` already removed `VIRTUAL_ENV`.

## Interface

In `child_env`: `VENV_NAMES: tuple[str, ...]` (the five variable names above); `without_venv(env: Mapping[str, str]) -> dict[str, str]`; keyword `strip_venv: bool = False` on `scrub(env, *, keep=(), drop=(), strip_venv=False)` and on `scrub_current(*, keep=(), drop=(), strip_venv=False)`.
