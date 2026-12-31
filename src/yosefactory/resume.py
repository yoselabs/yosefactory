from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from any_pipeline import Entry, Journal, Limit, Stage, StageRecord, fingerprint

if TYPE_CHECKING:
    from collections.abc import Callable

    from any_pipeline.stage import Fn, Run

__all__ = ["START_NODE", "Checkpoint", "Journaled", "RunChangedError", "WorkflowChangedError", "check_workflow", "same_start"]

START_NODE = "__start__"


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


class RunChangedError(Exception):
    pass


class WorkflowChangedError(RunChangedError):
    def __init__(self, run_id: str, digest: str) -> None:
        super().__init__(f"run {run_id} started with another workflow; resume it with the same one, or start a new run id")
        self.digest = digest


async def _start_record(journal: Journal, run_id: str) -> str | None:
    fp = fingerprint(START_NODE, "", run_id)
    return next((entry.value for entry in await journal.read(run_id) if entry.fingerprint == fp), None)


async def check_workflow(journal: Journal, run_id: str, digest: str) -> None:
    was = await _start_record(journal, run_id)
    if was is not None and json.loads(was)["plan"] != digest:
        raise WorkflowChangedError(run_id, digest)


async def same_start(journal: Journal, guard: Callable[[], None], run_id: str, digest: str, task: str) -> None:
    await check_workflow(journal, run_id, digest)
    now = json.dumps({"plan": digest, "task": hashlib.sha256(task.encode()).hexdigest()})
    was = await _start_record(journal, run_id)
    if was is None:
        await journal.append(Entry(run_id, fingerprint(START_NODE, "", run_id), now, time.time()), guard=guard)
    elif was != now:
        message = f"run {run_id} started with another task; resume it with the same one, or start a new run id"
        raise RunChangedError(message)
