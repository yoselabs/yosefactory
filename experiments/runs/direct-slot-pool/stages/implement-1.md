# Add a slot pool of leased git worktrees

## Outcome and proof
Outcome: reusable per-run checkouts, never shared. Proof: tests/test_slots.py (14 tests) incl. a killed holder process freeing its slot.

## What and why
src/yosefactory/slots.py: Pool.ensure (worktrees via git-porcelain, `.yose/` in info/exclude), status, acquire (any-lease try_claim per slot, dirty check, hard reset), Lease, Blocked.prompt, NoFreeSlotError.

## Proof
- .venv/bin/python -m pytest -q: 18 passed
- ruff check / format, pyrefly check on src and tests: clean / 0 errors

## Not verified
- Slots order numerically (slot-2 before slot-10). Leases live in `<root>/.leases`.
- pyproject.toml not edited: any-lease and git-porcelain are not declared dependencies (deptry may flag it).

## Noticed, not changed
nothing
