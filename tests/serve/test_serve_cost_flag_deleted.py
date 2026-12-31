from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.cost_runs import SLOTS, Clock, card, finished_run, running_run
from yosefactory.serve.fake import lease_slots
from yosefactory.serve.model import ReadModel

if TYPE_CHECKING:
    from pathlib import Path

    from yosefactory.serve.sources import Row


def _model(repo: Path) -> ReadModel:
    return ReadModel(repo, slots=lease_slots(repo, SLOTS))


def _cards(model: ReadModel, *runs: str) -> list[Row]:
    model.refresh()
    snapshot = model.snapshot_tree()
    return [card(snapshot, run) for run in runs]


def _flag(usual: float) -> Row:
    return {"spent": 0.3, "usual": usual, "isMinimum": False}


@pytest.mark.parametrize(
    ("history", "before", "after"),
    [((0.14, 0.1, 0.1, 0.12), _flag(0.11), _flag(0.1)), ((0.1, 0.1, 0.1), _flag(0.1), None)],
    ids=["recalculated", "disappears"],
)
def test_a_deleted_event_file_is_forgotten_until_it_is_back(
    tmp_path: Path, history: tuple[float, ...], before: Row, after: Row | None
) -> None:
    clock = Clock()
    for n, cost in enumerate(history):
        finished_run(tmp_path, f"past-{n}", clock, cost)
    running_run(tmp_path, "now", clock, 0.3).finish()
    model = _model(tmp_path)
    at_first = _cards(model, "now", "past-0")
    assert at_first[0]["costFlag"] == before

    path = tmp_path / ".yose" / "events" / "past-0.jsonl"
    content = path.read_bytes()
    path.unlink()
    found = _cards(model, "now", "past-0")
    assert found[0].get("costFlag") == after
    assert found == _cards(_model(tmp_path), "now", "past-0")

    path.write_bytes(content)
    assert _cards(model, "now", "past-0") == at_first
