# Refuse an infinite elapsed in PhaseClock

## Outcome and proof
Outcome: `PhaseClock(elapsed=inf)` raises ValueError naming `elapsed`, like negative and NaN. Proof: `inf` added to the existing parametrized test, red before the change, green after.

## What and why
packages/any-clock/src/any_clock/clock.py:44 the check is now `0 <= elapsed < math.inf` (NaN and -inf still fail); message says "finite". Test case added at packages/any-clock/tests/test_phase_clock.py:281 (existing test extended).

## Proof
pytest packages/any-clock/tests (before src change): 1 failed, 33 passed
pytest packages/any-clock/tests: 34 passed
ruff check / ruff format --check packages/any-clock: all passed

## Not verified
pyrefly not run (not available offline); the change is a plain comparison.

## Noticed, not changed
nothing
