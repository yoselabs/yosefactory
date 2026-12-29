# Select subfolder repo tests and close the any-gate audit gaps

## Outcome and proof
Subfolder repo tests and unnamed helpers select correctly, read_files skips caches, two audits added; proved by new tests in test_python_selection.py and test_reads_audit.py.

## What and why
rules.py: skipped/walk_files/repo_test_files (pruned walk); read_files uses it. select.py `_fitness` finds nested tests, `_unnamed_helper` selects the whole folder. reads_audit.py: `_no_effect_readers` (audit), `_walks_the_repo` (audit_repo_tests).

## Proof
ruff check/format on the package: clean. pytest packages/any-gate-python/tests (minus test_pytest_stages, which fails identically on base here): 92 passed.

## Not verified
pyrefly not run; test_pytest_stages fails before and after in this environment; "`*` pattern names it" counts `!` patterns as naming.

## Noticed, not changed
nothing
