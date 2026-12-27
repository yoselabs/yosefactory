`any_lease.Pacer` spaces calls on a key across processes (`wait`, `apace`, `reserve`). When one worker sees that a whole pool is blocked (say for an hour), the other workers keep taking slots and hitting the block. Give the pacer a shared "blocked until" time per key, kept beside the pacing state under the same root so that every `Pacer` on that root, in this process or another one, sees it.

Behaviour:
- `penalize(key, seconds, reason="")` blocks the key until `max(existing block, now + seconds)` and returns that wall-clock time. A shorter penalty never shortens a running longer one, and the reason kept is the reason of the penalty that set the current end. Negative `seconds` raises `ValueError` whose message contains "negative".
- While a block runs, `wait`, `apace` and `reserve` never hand out a slot before its end: the first slot after a penalty is the block's end (or later, when slots were already booked past it), and later calls pace on from there with the usual spacing. A key that was never penalized paces exactly as before.
- `blocked_until(key)` returns the end of the block, or `None` when the key is not blocked or the block's end is now or in the past.
- `clear(key)` lifts the block and leaves the booked pacing slots as they are; clearing a key with no block does nothing.
- `status(key)` returns a frozen `PaceStatus(next_slot, blocked_until, reason)`: `next_slot` is the time `reserve` would return right now (never before now, never before the block's end), `blocked_until` as above, `reason` the running block's reason or `""`. Reading the status books no slot, and for a key that was never paced or penalized it creates no file under the root.
- Blocks are per key. The injected `clock` is the only source of "now"; state must be safe against other processes using the same root at the same time, like the pacing slot is.

## Interface

- `Pacer.penalize(key: str, seconds: float, *, reason: str = "") -> float`
- `Pacer.blocked_until(key: str) -> float | None`
- `Pacer.clear(key: str) -> None`
- `Pacer.status(key: str) -> PaceStatus`
- `PaceStatus`: frozen dataclass with fields `next_slot: float`, `blocked_until: float | None`, `reason: str`, importable as `from any_lease import PaceStatus`.
