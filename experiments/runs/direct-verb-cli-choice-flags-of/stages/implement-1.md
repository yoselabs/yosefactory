# Split verb_cli.flags_of into flags_of and choice_flags_of

## Outcome and proof
Remove the bool-mode `choices` parameter; add public `choice_flags_of`; VerbCli keeps choices. Proved by test_verbs.py and the bool-modes arch test.

## What and why
packages/verb-cli/src/verb_cli/__init__.py: `flags_of(fn)`, new `choice_flags_of(fn)`, shared private `_specs_of`; export added. verbs.py uses `choice_flags_of`. README, docstring, allowlist row in tests/test_arch_bool_modes.py and docs/bool-modes-triage.md row removed.

## Proof
PYTHONPATH=packages/verb-cli/src pytest packages/verb-cli tests/test_arch_bool_modes.py: 31 passed
ruff check / format --check: clean

## Not verified
Full gate, mypy.

## Noticed, not changed
nothing
