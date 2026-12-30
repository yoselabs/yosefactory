from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from any_pipeline import Entry, Journal, Limit, Stage, StageRecord, fingerprint

if TYPE_CHECKING:
    from collections.abc import Callable

    from any_pipeline.stage import Fn, Run

__all__ = ["Checkpoint", "Journaled"]


@dataclass(frozen=True, slots=True)
class Checkpoint[I, O]:
    journal: Journal
    version: str
    guard: Callable[[], None]
    input_of: Callable[[I], object]
    encode: Callable[[O], str]
    decode: Callable[[str], O]


class Journaled[I, O](Stage[I, O]):
    def __init__(
        self,
        name: str,
        fn: Fn[I, O],
        limit: Limit,
        *,
        checkpoint: Checkpoint[I, O],
    ) -> None:
        super().__init__(name, fn, limit)
        self._journal, self._version, self._guard = checkpoint.journal, checkpoint.version, checkpoint.guard
        self._input_of, self._encode, self._decode = checkpoint.input_of, checkpoint.encode, checkpoint.decode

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
