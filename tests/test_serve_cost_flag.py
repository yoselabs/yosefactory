from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.cost_runs import SLOTS, Clock, Setup, card, finished_run, partly_reported_run, running_run, unreported_attempt
from yosefactory.serve.fake import lease_slots
from yosefactory.serve.model import ReadModel

if TYPE_CHECKING:
    from pathlib import Path

    from yosefactory.serve.sources import Row


def _model(repo: Path) -> ReadModel:
    return ReadModel(repo, slots=lease_slots(repo, SLOTS))


def _card(model: ReadModel, run: str = "now") -> Row:
    model.refresh()
    return card(model.snapshot_tree(), run)


def _history(repo: Path, clock: Clock, *costs: float) -> None:
    for n, cost in enumerate(costs):
        finished_run(repo, f"past-{n}", clock, cost)


def _flag(spent: float, usual: float, *, at_least: bool = False) -> Row:
    return {"spent": spent, "usual": usual, "isMinimum": at_least}


@pytest.mark.parametrize(
    ("usual", "spent", "flag"),
    [
        (0.10, 0.20, _flag(0.2, 0.1)),
        (0.10, 0.1999, None),
        (0.10006, 0.20013, _flag(0.2001, 0.1001)),
        (0.10004, 0.20006, None),
        (0.10, 0.90, _flag(0.9, 0.1)),
        (0.0, 0.90, None),
    ],
)
def test_a_running_run_is_flagged_from_twice_the_usual_cost(tmp_path: Path, usual: float, spent: float, flag: Row | None) -> None:
    clock = Clock()
    _history(tmp_path, clock, usual, usual, usual)
    _run = running_run(tmp_path, "now", clock, spent)

    found = _card(_model(tmp_path))

    assert found["lane"] == "run"
    assert found.get("costFlag") == flag
    assert ("costFlag" in found) == (flag is not None)


@pytest.mark.parametrize("result", ["done", "failed", "stuck", "stopped", ""])
def test_the_flag_stays_after_the_run_ends(tmp_path: Path, result: str) -> None:
    clock = Clock()
    _history(tmp_path, clock, 0.10, 0.10, 0.10)
    run = running_run(tmp_path, "now", clock, 0.90)
    model = _model(tmp_path)
    assert _card(model)["lane"] == "run"

    if result:
        run.finish(result)
    else:
        run.release()

    found = _card(model)
    assert found["lane"] == ("done" if result == "done" else "hold")
    assert found["costFlag"] == _flag(0.9, 0.1)


@pytest.mark.parametrize(("known", "flag"), [(0.20, _flag(0.2, 0.1, at_least=True)), (0.19, None)])
def test_partly_reported_cost_is_flagged_on_the_known_part(tmp_path: Path, known: float, flag: Row | None) -> None:
    clock = Clock()
    _history(tmp_path, clock, 0.10, 0.10, 0.10)
    _run = partly_reported_run(tmp_path, "now", clock, known)

    assert _card(_model(tmp_path)).get("costFlag") == flag


def test_a_run_with_no_reported_cost_is_not_flagged(tmp_path: Path) -> None:
    clock = Clock()
    _history(tmp_path, clock, 0.10, 0.10, 0.10)
    unreported_attempt(running_run(tmp_path, "now", clock, None))

    assert "costFlag" not in _card(_model(tmp_path))


def test_a_run_with_no_workflow_is_not_flagged(tmp_path: Path) -> None:
    clock = Clock()
    for n in range(3):
        finished_run(tmp_path, f"past-{n}", clock, 0.10, setup=Setup(workflow=""))
    _run = running_run(tmp_path, "now", clock, 0.90, setup=Setup(workflow=""))

    assert "costFlag" not in _card(_model(tmp_path))


@pytest.mark.parametrize(
    ("second_version", "usual"),
    [((0.60, 0.90, 2.00, 3.00), 0.60), ((0.60, 0.90, 3.00), 0.45)],
    ids=["odd", "even"],
)
def test_the_usual_cost_is_the_median_of_the_other_done_runs_of_the_workflow(
    tmp_path: Path, second_version: tuple[float, ...], usual: float
) -> None:
    clock = Clock()
    _history(tmp_path, clock, 0.10, 0.20, 0.30)
    for n, cost in enumerate(second_version):
        finished_run(tmp_path, f"v2-{n}", clock, cost, setup=Setup(version=2))
    for n, cost in enumerate((0.01, 0.02)):
        finished_run(tmp_path, f"failed-{n}", clock, cost, setup=Setup(result="failed"))
        finished_run(tmp_path, f"other-{n}", clock, cost, setup=Setup(workflow="other"))
        partly_reported_run(tmp_path, f"partly-{n}", clock, cost, setup=Setup(slot="slot-3")).finish()
    finished_run(tmp_path, "now", clock, 10.0, setup=Setup(version=2))

    assert _card(_model(tmp_path))["costFlag"] == _flag(10.0, usual)


def test_the_flag_follows_the_history_as_runs_arrive_and_files_are_replaced(tmp_path: Path) -> None:
    clock = Clock()
    _history(tmp_path, clock, 0.10, 0.10)
    _run = running_run(tmp_path, "now", clock, 0.90)
    model = _model(tmp_path)
    assert "costFlag" not in _card(model), "2 comparable runs are too few"

    finished_run(tmp_path, "past-2", clock, 0.10)
    assert _card(model)["costFlag"] == _flag(0.9, 0.1), "3 comparable runs are enough"

    (tmp_path / ".yose" / "events" / "past-2.jsonl").write_text("")
    assert "costFlag" not in _card(model), "a replaced file's old lines are forgotten"
