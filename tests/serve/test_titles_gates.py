from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING

import pytest
from any_lease import Occupant, Waiting
from gate_runner.runlog import open_run
from process_lock import Holder

from tests.test_serve_model import T0, Clock, _by, _model, object_dict, object_rows
from yosefactory.checks.watch import GateWatch
from yosefactory.events import EventLog
from yosefactory.serve.fake import FakeRun
from yosefactory.serve.intents import append_line

if TYPE_CHECKING:
    from pathlib import Path


def test_a_subtask_title_is_clean_whole_and_its_ids_are_separate(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    long = "F-20261231-c21c/T1: " + "make the server tell the page how costly a run was, word by word, so that nothing is cut mid-word ever"
    run.start(long, "slot-1")
    run.node_start("implement", model="claude-opus-4")
    model = _model(tmp_path)
    model.refresh()
    ticket = object_dict(object_dict(model.snapshot_tree(clock.now)["tickets"])["r"])
    assert (ticket["feature"], ticket["subtask"]) == ("F-20261231-c21c", "T1")
    title = str(ticket["title"])
    assert not title.startswith("F-")
    assert title.endswith("…")
    assert len(title) <= 101
    assert " …" not in title
    assert object_dict(object_dict(model.snapshot_tree(clock.now)["statuses"])["r"])["harness"] == "?", "unknown, never guessed"


def test_the_attempt_shown_is_the_one_the_step_is_on_even_after_a_wait_and_work_done_counts_cache_writes(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    path = tmp_path / ".yose" / "events" / "r.jsonl"
    run.node_start("implement", 1)
    run.node_end("implement", ok=False)
    run.node_start("implement", 2)
    append_line(path, {"at": clock(), "type": "tokens", "input": 100, "cached": 0, "cache_write": 90, "output": 7})
    append_line(path, {"at": clock(), "type": "node", "node": "implement", "attempt": 2, "state": "waiting", "until": T0 + 99})
    model = _model(tmp_path)
    model.refresh()
    line = _by(model.snapshot_tree(clock.now)["runLines"])["r"]
    assert object_dict(line["position"])["attempt"] == 2
    assert (line["freshTokens"], line["workTokens"]) == (10.0, 107.0)


def test_the_newest_gate_of_a_run_is_folded_with_its_strings_clamped_and_older_ones_replaced(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    path = tmp_path / ".yose" / "events" / "r.jsonl"
    first = {"type": "gate", "node": "gate", "attempt": 1, "done": False, "steps": [{"step": "lint", "state": "running", "lane": 0}]}
    append_line(path, {"at": clock(), **first})
    final = {
        "type": "gate",
        "node": "gate",
        "attempt": 1,
        "done": True,
        "queue": {"state": "waiting", "for": "a heavy slot", "since": 5.0, "holder": {"who": "run-x\x00", "pid": 7, "since": 99.0}},
        "steps": [
            {"step": "test\x07", "state": "fail", "lane": 1, "seconds": 12.5, "slow": True, "tail": "x" * 9000, "why": "boom"},
            {"step": "lint", "state": "pass", "lane": 0, "seconds": 1.0, "usualSec": 1.2},
        ],
    }
    append_line(path, {"at": clock(), **final})
    model = _model(tmp_path)
    model.refresh()
    gate = object_dict(object_dict(model.snapshot_tree(clock.now)["gates"])["r"])
    assert gate["done"] is True
    steps = object_rows(gate["steps"])
    assert [s["step"] for s in steps] == ["test", "lint"], "control characters are dropped"
    assert len(str(steps[0]["tail"])) == 4096
    assert (steps[0]["slow"], steps[1]["usualSec"]) == (True, 1.2)
    assert object_dict(gate["queue"])["holder"] == {"who": "run-x", "since": 99.0}
    assert [s["lane"] for s in steps] == [1, 0]


def test_the_harness_comes_from_the_start_event_of_the_step_before_the_ledger(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    append_line(
        tmp_path / ".yose" / "events" / "r.jsonl",
        {"at": clock(), "type": "start", "node": "implement", "attempt": 1, "pid": 5, "model": "gpt-5", "harness": "codex"},
    )
    model = _model(tmp_path)
    model.refresh()
    assert object_dict(object_dict(model.snapshot_tree(clock.now)["statuses"])["r"])["harness"] == "codex"


def test_what_was_spent_counts_every_attempt_of_a_run_id_and_the_latest_is_a_detail(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.usage("claude", "opus", cost_usd=3.0)
    run.usage("claude", "opus", cost_usd=0.8)
    append_line(tmp_path / ".yose" / "events" / "r.jsonl", {"at": clock(), "type": "end", "node": "implement", "cost_usd": 0.8})
    model = _model(tmp_path)
    model.refresh()
    tree = model.snapshot_tree(clock.now)
    line = _by(tree["runLines"])["r"]
    assert (line["costUsd"], line["latestUsd"]) == (pytest.approx(3.8), pytest.approx(0.8))
    assert _by(tree["cards"])["r"]["cost"] == pytest.approx(3.8)
    assert _by(tree["costs"], "run")["r"]["spent"] == pytest.approx(3.8)


def test_a_gate_recorded_by_the_real_gate_runner_reaches_the_snapshot_with_its_lanes_and_lock_holder(tmp_path: Path) -> None:
    clock = Clock()
    fake = FakeRun(tmp_path, "r", clock=clock)
    fake.start("t", "slot-1")
    gate_opened_at = time.time()
    run = open_run(tmp_path, {"GATE_LOG_ROOT": str(tmp_path / "logs"), "PATH": os.environ["PATH"]}, argv=["gate"], runner="just")
    assert run is not None
    holder = Holder(pid=4242, created=1234.0, label="run 7gq")
    run.queued(Waiting("check", 1, 0.0, (Occupant(0, holder),)))
    run.plan(["lint", "test"], {}, {})
    for name in ("lint", "test"):
        run.mark(name, "running")
        run.launched(name)
    run.queued(Waiting("check", 1, 0.0, (Occupant(0, holder),)))
    path = tmp_path / ".yose" / "events" / "r.jsonl"
    watch = GateWatch(EventLog(path), "gate", 1, run.root)
    watch.began = gate_opened_at
    watch.poll(final=True)
    model = _model(tmp_path)
    model.refresh()
    gate = object_dict(object_dict(model.snapshot_tree(clock.now)["gates"])["r"])
    steps = object_rows(gate["steps"])
    assert [s["step"] for s in steps] == ["lint", "test"]
    assert all(isinstance(s["lane"], int) for s in steps)
    assert sorted(int(str(s["lane"])) for s in steps) == [0, 1], "two steps that ran together sit on two lines"
    holder_seen = object_dict(object_dict(gate["queue"])["holder"])
    assert holder_seen["who"] == "run 7gq"
    assert holder_seen["since"] == pytest.approx(1234.0)
    assert "pid" not in holder_seen
