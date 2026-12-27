# Add ConfigLayers.load_file with extends inheritance

## Outcome and proof
- Load a TOML file plus the bases named by `extends`, merged and validated as `load` does; proved by tests in packages/layered-config/tests/test_layers.py.
- `Loaded.origin_of` names the winning file; tests cover files, flags, defaults and text.

## What and why
- layers.py: `extends` field, `load_file`, `_fold` (recursion, cycle/depth/read/type refusals), `_overlay` (merge), `_layered` (shared tail of `load`), `Loaded.origins`/`origin_of`.

## Proof
- PYTHONPATH=packages/layered-config/src pytest packages/layered-config/tests --noconftest: 30 passed
- ruff check packages/layered-config: All checks passed
- mypy packages/layered-config: Success

## Not verified
- Cycle detail shows the whole chain from the top file. List keys' origin is the last file that set them. Root conftest plugin (blueprint) unavailable; full gate not run.

## Noticed, not changed
- nothing
