from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from any_tracker import Held

from tests.test_serve_model import Clock, _by, _model, object_dict, object_rows
from yosefactory.feature.derive import Inputs, derive
from yosefactory.feature.ports import Item, Run, Status
from yosefactory.feature.record import Feature
from yosefactory.serve import views
from yosefactory.serve.adapters import configured_lanes
from yosefactory.serve.fake import FakeRun
from yosefactory.serve.intents import Inbox, IntentError
from yosefactory.serve.model import SlotRow

if TYPE_CHECKING:
    from pathlib import Path

TASK = "F-20261231-c21c/T2: Put costFlag on the board card"


def _failed(tmp_path: Path, clock: Clock, run: str, task: str = TASK) -> None:
    fake = FakeRun(tmp_path, run, clock=clock)
    fake.start(task, "slot-1")
    fake.node_start("implement")
    fake.node_end("implement", ok=False)
    fake.finish("failed", "implement")


def _need_ids(snap: dict[str, object]) -> list[str]:
    return [str(object_dict(r)["id"]) for r in object_rows(snap["needRuns"])]


def test_a_failed_run_replaced_by_a_later_attempt_never_asks_for_the_owner(tmp_path: Path) -> None:
    clock = Clock()
    _failed(tmp_path, clock, "old")
    clock()
    _failed(tmp_path, clock, "new")
    model = _model(tmp_path)
    model.refresh()
    snap = model.snapshot_tree(clock.now)
    assert _need_ids(snap) == ["new"]
    assert object_dict(object_dict(snap["runs"])["old"])["state"] == "superseded"
    assert model.replaced("old")
    assert not model.replaced("new")


def test_a_failed_run_of_a_merged_subtask_is_obsolete_and_a_parked_one_is_parked(tmp_path: Path) -> None:
    clock = Clock()
    _failed(tmp_path, clock, "gone")
    _failed(tmp_path, clock, "held", "F-20261231-c21c/T9: Remove the stale xfail")
    model = _model(tmp_path)
    model.set_tasks({"F-20261231-c21c/T2": "merged", "F-20261231-c21c/T9": "parked"})
    model.refresh()
    snap = model.snapshot_tree(clock.now)
    runs = object_dict(snap["runs"])
    assert (object_dict(runs["gone"])["state"], object_dict(runs["held"])["state"]) == ("superseded", "parked")
    assert _need_ids(snap) == []


def test_a_run_with_saved_work_is_parked(tmp_path: Path) -> None:
    clock = Clock()
    _failed(tmp_path, clock, "saved")
    model = _model(tmp_path)
    model.parked = lambda: frozenset({"saved"})
    model.refresh()
    assert object_dict(object_dict(model.snapshot_tree(clock.now)["runs"])["saved"])["state"] == "parked"


def test_slot_pool_states_map_to_floor_rows_with_leftovers_named(tmp_path: Path) -> None:
    clock = Clock()
    _failed(tmp_path, clock, "r")
    model = _model(tmp_path)
    model.slots = lambda: [
        SlotRow("a", "blocked", ("x.py",), "r", "T2", "dirty"),
        SlotRow("b", "broken", (), "", "", "no disk"),
        SlotRow("c", "unprepared"),
        SlotRow("d", "free"),
    ]
    model.refresh()
    floor = _by(model.snapshot_tree(clock.now)["slots"])
    assert floor["a"]["state"] == "look"
    assert "leftovers from r" in str(floor["a"]["idleWhy"])
    assert floor["b"]["state"] == "look"
    assert floor["c"]["idleWhy"] == "not set up yet"
    assert floor["d"]["state"] == "free"


def test_spend_counts_priced_and_unpriced_launches_and_no_fresh_token_claim() -> None:
    now = 1_800_000_000.0
    rows: list[dict[str, object]] = [
        {"at": now - 10, "cost_usd": 1.5, "input": 10, "cache_write": 20, "output": 5},
        {"at": now - 5, "input": 1, "output": 1},
    ]
    spend = views.spend(rows, now)
    assert spend["launches"] == 2
    assert spend["unpriced"] == 1
    assert spend["usd"] == pytest.approx(1.5)
    assert spend["workTokens"] == 37
    assert "freshTokens" not in spend


def test_a_configured_license_without_runs_is_listed_and_a_missing_program_is_unavailable(tmp_path: Path) -> None:
    rows = configured_lanes({"PATH": str(tmp_path)})()
    assert [r["name"] for r in rows] == ["claude"]
    assert "not installed" in str(rows[0]["unavailable"])
    lanes = views.with_configured([], rows)
    assert lanes[0]["unused"] is True


def test_retry_of_a_replaced_run_is_refused_and_a_built_task_has_its_own_state(tmp_path: Path) -> None:
    clock = Clock()
    _failed(tmp_path, clock, "old")
    clock()
    _failed(tmp_path, clock, "new")
    model = _model(tmp_path)
    model.refresh()
    inbox = Inbox(tmp_path)
    with pytest.raises(IntentError) as caught:
        inbox.submit({"kind": "retry", "run": "old"}, model)
    assert caught.value.status == 409
    item = Item("F/T1", "t", "a", "b", (), (), "F")
    held = Held("1", "F/T1", "fp", closed=False, status="in_progress")
    inputs = Inputs(
        Feature("F", spec_revision=1, planned="x", branch="b"),
        None,
        [item],
        {"F/T1": [Run("F/T1", 1, "built", "h")]},
        [],
        Status("t"),
        [],
        [],
    )
    assert derive(replace(inputs, held={"F/T1": held})).tasks[0].state == "built"
