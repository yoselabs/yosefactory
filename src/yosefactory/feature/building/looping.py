from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from any_ticket_loop import Config, JsonStore, Loop

from yosefactory.feature.building.runner import FeatureRunner
from yosefactory.feature.controller import wanted_items

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from any_tracker import Claim, Dispatch, Held

    from yosefactory.feature.ports import Builder, Integrator, Item, Tasks
    from yosefactory.feature.record import Record

__all__ = ["MAX_ATTEMPTS", "Subtasks", "Where", "holder", "make_loop"]

MAX_ATTEMPTS = 3
STOP_AFTER_PARKED = 3


def holder(feature: str) -> str:
    return f"yose-{feature}"


@dataclass(frozen=True, slots=True)
class Where:
    state: Path
    slots: int
    clock: Callable[[], float] = time.time
    repo: Path | None = None
    guard: Callable[[Item, str, str], str] | None = None


class Subtasks:
    def __init__(self, inner: Dispatch, feature: str) -> None:
        self._inner, self._feature = inner, feature

    def ready(self, label: str, /) -> Sequence[Held]:
        return [h for h in self._inner.ready(label) if h.key != self._feature]

    def claim(self, task: Held, holder: str, /) -> Claim:
        return self._inner.claim(task, holder)

    def renew(self, claim: Claim, /) -> None:
        self._inner.renew(claim)

    def release(self, claim: Claim, /) -> None:
        self._inner.release(claim)

    def close_claimed(self, claim: Claim, reason: str, /) -> Held:
        return self._inner.close_claimed(claim, reason)

    def park(self, claim: Claim, reason: str, /) -> Held:
        return self._inner.park(claim, reason)


def make_loop(record: Record, tasks: Tasks, builder: Builder, integrator: Integrator, where: Where) -> Loop:
    feature = record.feature
    runner = FeatureRunner(where.state / "runner.json", feature, builder, integrator, lambda: wanted_items(record))
    runner.repo = where.repo
    runner.guard = where.guard
    config = Config(
        f"subtask:{feature}",
        holder(feature),
        where.slots,
        max_attempts=MAX_ATTEMPTS,
        stop_after_parked=STOP_AFTER_PARKED,
        now=where.clock,
    )
    return Loop(tasks.tracker, Subtasks(tasks.dispatch, feature), runner, JsonStore(where.state / "loop.json"), config)
