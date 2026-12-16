"""A stage that resumes from the Journal: a finished stage is read back, never run twice; an interrupted one runs again."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, override

from any_pipeline import Entry, Journal, Limit, Stage, StageRecord, fingerprint

if TYPE_CHECKING:
    from collections.abc import Callable

    from any_pipeline.stage import Fn, Run

__all__ = ["Journaled"]


class Journaled[I, O](Stage[I, O]):
    """A :class:`Stage` whose result is journaled under ``run.key`` after it finishes and read back on a later run.

    A journal entry is reused only when stage name, ``version`` and the digest of ``input_of(item)`` all match. A stage the
    journal does not hold (never started, or killed mid-way) runs again. The write goes through ``guard``, which raises when
    this writer lost its turn (``lambda: fence.check(claim)``): that stage then fails and writes nothing.
    """

    def __init__(
        self,
        name: str,
        fn: Fn[I, O],
        limit: Limit,
        *,
        journal: Journal,
        version: str,
        guard: Callable[[], None],
        input_of: Callable[[I], object],
        encode: Callable[[O], str],
        decode: Callable[[str], O],
    ) -> None:
        super().__init__(name, fn, limit)
        self._journal, self._version, self._guard = journal, version, guard
        self._input_of, self._encode, self._decode = input_of, encode, decode

    @override
    async def execute(self, item: I, run: Run) -> O:
        fp = fingerprint(self.name, self._version, self._input_of(item))
        for entry in await self._journal.read(run.key):
            if entry.fingerprint == fp:
                run.record(StageRecord(run.key, self.name, 0.0, 0, ok=True, skipped=True))
                return self._decode(entry.value)
        out = await super().execute(item, run)
        await self._journal.append(Entry(run.key, fp, self._encode(out), time.time()), guard=self._guard)
        return out
