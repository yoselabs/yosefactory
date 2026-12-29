# Describe plugin files and directories by parsing only

## Outcome and proof
Outcome: list a plugin dir's declaration + top-level functions without executing code, total per file. Proof: tests/test_describe.py (incl. a never-executed marker test).

## What and why
packages/plugin-surface/src/plugin_surface/_describe.py: Described, Problem, describe_file (ast.parse + ast.literal_eval), describe_directory (sorted glob, non-dirs). Exported in __init__.py __all__. Last module-level assignment wins; annotated form supported.

## Proof
pytest packages/plugin-surface: 26 passed; ruff check: All checks passed; ruff format --check: already formatted

## Not verified
pyrefly run outside the repo config (reports unused-ignore on the pre-existing test too); full make check not run. Directories matching the glob are skipped; broken symlinks report unreadable.

## Noticed, not changed
nothing
