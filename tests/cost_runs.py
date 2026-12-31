from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from yosefactory.serve.fake import FakeRun, Workflow
from yosefactory.serve.intents import append_line

if TYPE_CHECKING:
    from pathlib import Path

    from yosefactory.serve.sources import Row

T0 = 1_800_000_000.0
SLOTS = ("slot-1", "slot-2", "slot-3", "slot-4")


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        self.now += 1
        return self.now


@dataclass(frozen=True, slots=True)
class Setup:
    workflow: str = "w"
    version: int = 1
    result: str = "done"
    slot: str = "slot-1"


_SETUP = Setup()


def running_run(repo: Path, run: str, clock: Clock, cost: float | None, *, setup: Setup = _SETUP) -> FakeRun:
    fake = FakeRun(repo, run, clock=clock)
    path = f"workflows/{setup.workflow}.yaml" if setup.workflow else ""
    plan = {"name": setup.workflow, "version": setup.version}
    fake.start(f"task {run}", setup.slot, workflow=Workflow(path=path, plan=plan))
    fake.node_start("implement")
    fake.node_end("implement", cost_usd=cost)
    return fake


def finished_run(repo: Path, run: str, clock: Clock, cost: float | None, *, setup: Setup = _SETUP) -> FakeRun:
    fake = running_run(repo, run, clock, cost, setup=replace(setup, slot="slot-4"))
    fake.finish(setup.result)
    return fake


def unreported_attempt(fake: FakeRun) -> None:
    path = fake.repo / ".yose" / "events" / f"{fake.run}.jsonl"
    append_line(path, {"at": fake.clock(), "type": "end", "node": "implement", "attempt": 2, "status": "done"})


def partly_reported_run(repo: Path, run: str, clock: Clock, known: float, *, setup: Setup = _SETUP) -> FakeRun:
    fake = running_run(repo, run, clock, known, setup=setup)
    unreported_attempt(fake)
    return fake


def card(snapshot: Row, run: str) -> Row:
    cards = snapshot["cards"]
    assert isinstance(cards, list)
    rows: list[Row] = cards
    return next(row for row in rows if row["id"] == run)
