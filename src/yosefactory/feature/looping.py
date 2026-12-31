from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from any_ticket_loop import Config, JsonStore, Loop

from yosefactory.feature.controller import wanted_items
from yosefactory.feature.runner import FeatureRunner

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from yosefactory.feature.ports import Builder, Integrator, Tasks
    from yosefactory.feature.record import Record

__all__ = ["MAX_ATTEMPTS", "Where", "make_loop"]

MAX_ATTEMPTS = 3
STOP_AFTER_PARKED = 3


@dataclass(frozen=True, slots=True)
class Where:
    state: Path
    slots: int
    clock: Callable[[], float] = time.time


def make_loop(record: Record, tasks: Tasks, builder: Builder, integrator: Integrator, where: Where) -> Loop:
    feature = record.feature
    runner = FeatureRunner(where.state / "runner.json", feature, builder, integrator, lambda: wanted_items(record))
    config = Config(
        f"subtask:{feature}",
        f"yose-{feature}",
        where.slots,
        max_attempts=MAX_ATTEMPTS,
        stop_after_parked=STOP_AFTER_PARKED,
        now=where.clock,
    )
    return Loop(tasks.tracker, tasks.dispatch, runner, JsonStore(where.state / "loop.json"), config)
