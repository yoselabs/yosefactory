from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from any_lease import Leases

from tests.cost_runs import SLOTS, Clock, card, finished_run, running_run
from yosefactory.serve.fake import Workflow, lease_slots
from yosefactory.serve.intents import append_line
from yosefactory.serve.model import ReadModel

if TYPE_CHECKING:
    from pathlib import Path

    from yosefactory.serve.fake import FakeRun
    from yosefactory.serve.sources import Row


def _model(repo: Path) -> ReadModel:
    return ReadModel(repo, slots=lease_slots(repo, SLOTS))


def _card(model: ReadModel) -> Row:
    model.refresh()
    return card(model.snapshot_tree(), "now")


def _finish_each(repo: Path, prefix: str, clock: Clock, *costs: float) -> list[FakeRun]:
    return [finished_run(repo, f"{prefix}-{n}", clock, cost) for n, cost in enumerate(costs)]


def _resume(fake: FakeRun, cost: float, slot: str = "slot-1") -> None:
    fake.start(f"task {fake.run}", slot, workflow=Workflow(path="workflows/w.yaml", plan={"name": "w", "version": 1}))
    fake.node_start("implement")
    fake.node_end("implement", cost_usd=cost)


def _flag(usual: float, spent: float = 0.3) -> Row:
    return {"spent": spent, "usual": usual, "isMinimum": False}


@pytest.mark.parametrize("result", ["done", "failed", "stuck", "stopped", ""])
@pytest.mark.parametrize(
    ("history", "later", "flag"),
    [((0.1, 0.1, 0.5), 0.5, _flag(0.1)), ((0.5, 0.5, 0.5), 0.01, None)],
    ids=["flagged", "unflagged"],
)
def test_an_ended_run_keeps_its_result(tmp_path: Path, result: str, history: tuple[float, ...], later: float, flag: Row | None) -> None:
    clock = Clock()
    past = _finish_each(tmp_path, "past", clock, *history)
    run = running_run(tmp_path, "now", clock, 0.3)
    if result:
        run.finish(result)
    else:
        run.release()
    model = _model(tmp_path)
    assert _card(model).get("costFlag") == flag

    _resume(past[0], 1.0, slot="slot-4")
    past[0].finish()
    assert _card(model).get("costFlag") == flag, "an earlier run resumed and finished at a new cost"

    _finish_each(tmp_path, "later", clock, later, later, later, later)
    assert _card(model).get("costFlag") == flag, "later runs finished"
    assert _card(_model(tmp_path)).get("costFlag") == flag, "a newly started server"


def test_a_resumed_run_follows_the_history_until_its_new_end(tmp_path: Path) -> None:
    clock = Clock()
    _finish_each(tmp_path, "past", clock, 0.1, 0.2, 0.3)
    run = running_run(tmp_path, "now", clock, 0.9)
    model = _model(tmp_path)
    assert _card(model)["costFlag"] == _flag(0.2, 0.9)

    _finish_each(tmp_path, "during", clock, 0.4)
    assert _card(model)["costFlag"] == _flag(0.25, 0.9), "a run in progress follows the history"

    run.finish("failed")
    _finish_each(tmp_path, "after", clock, 0.4, 0.4)
    assert _card(model)["costFlag"] == _flag(0.25, 0.9)

    _resume(run, 0.1)
    assert _card(model)["costFlag"] == _flag(0.35, 1.0), "resumed"

    run.finish()
    _finish_each(tmp_path, "last", clock, 0.01, 0.01, 0.01, 0.01)
    assert _card(model)["costFlag"] == _flag(0.35, 1.0), "fixed at the new end"


def _wait(run: FakeRun, kind: str) -> None:
    if kind == "owner":
        run.record.ask("q", "Merge?", ["Yes", "No"], node="implement")
    path = run.repo / ".yose" / "events" / f"{run.run}.jsonl"
    append_line(path, {"at": run.clock(), "type": "node", "node": "implement", "attempt": 1, "state": "waiting", "until": run.clock()})
    run.finish("waiting")


@pytest.mark.parametrize("kind", ["quota", "owner"])
@pytest.mark.parametrize(
    "case",
    [(0.5, 0.01, None, _flag(0.01)), (0.1, 0.5, _flag(0.1), None)],
    ids=["appears", "disappears"],
)
def test_a_waiting_run_follows_the_history_until_its_real_end(
    tmp_path: Path, kind: str, case: tuple[float, float, Row | None, Row | None]
) -> None:
    history, later, at_first, during_wait = case
    clock = Clock()
    _finish_each(tmp_path, "past", clock, history, history, history)
    run = running_run(tmp_path, "now", clock, 0.2)
    run.node_end("implement", cost_usd=0.1)
    _wait(run, kind)
    model = _model(tmp_path)
    found = _card(model)
    assert found["lane"] == "hold"
    assert found.get("costFlag") == at_first

    _finish_each(tmp_path, "during", clock, later, later, later, later)
    assert _card(model).get("costFlag") == during_wait

    _resume(run, 0.0)
    run.finish()
    _finish_each(tmp_path, "after", clock, *[history] * 6)

    assert _card(model).get("costFlag") == during_wait
    assert _card(_model(tmp_path)).get("costFlag") == during_wait


@pytest.mark.parametrize(
    ("history", "later", "held", "interrupted"),
    [(0.5, 0.01, _flag(0.01), None), (0.1, 0.5, None, _flag(0.1))],
    ids=["loses", "gains"],
)
def test_a_silent_run_is_judged_at_its_last_activity_once_interrupted(
    tmp_path: Path, history: float, later: float, held: Row | None, interrupted: Row | None
) -> None:
    clock = Clock()
    _finish_each(tmp_path, "past", clock, history, history, history)
    run = running_run(tmp_path, "now", clock, 0.3)
    _finish_each(tmp_path, "during", clock, later, later, later, later)
    model = _model(tmp_path)
    found = _card(model)
    assert (found["lane"], found.get("costFlag")) == ("run", held)

    run.release()
    found = _card(model)
    assert (found["lane"], found.get("costFlag")) == ("hold", interrupted)

    run.node_start("implement", attempt=2)
    _finish_each(tmp_path, "after", clock, *[history] * 6)
    assert _card(model).get("costFlag") == held, "judged at the newer activity"

    lease = Leases(tmp_path / ".yose" / "leases").try_claim("slot/slot-1", label="now")
    found = _card(model)
    assert lease is not None
    assert (found["lane"], found.get("costFlag")) == ("run", interrupted), "follows the history again"
    lease.release()
