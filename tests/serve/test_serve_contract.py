from __future__ import annotations

import json
from typing import TYPE_CHECKING

import jsonschema
import pytest
from factory_ui import event_schema, snapshot_schema

from tests.cost_runs import Clock as CostClock
from tests.cost_runs import card, finished_run, running_run
from yosefactory.serve.fake import FakeRun, ToolResult, lease_slots
from yosefactory.serve.model import ReadModel, Thresholds

if TYPE_CHECKING:
    from pathlib import Path

T0 = 1_800_000_000.0


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        self.now += 1
        return self.now


def _played(repo: Path) -> tuple[ReadModel, Clock]:
    clock = Clock()
    a, b, c = (FakeRun(repo, name, clock=clock) for name in ("run-a", "run-b", "run-c"))
    a.start("Add retry cap", "slot-1", budget_usd=2.0)
    b.start("Fix the parser", "slot-2")
    c.start("Lease check", "slot-3")
    for run, model in ((a, "sonnet"), (b, "gpt-5")):
        run.node_start("implement", model=model)
        run.tool("implement", "t1", "rg x", ToolResult(done=False))
        run.tool("implement", "t1", "rg x", ToolResult(done=True))
        run.tokens("implement", input_=3000, cached=2500, output=120, cache_write=300)
        run.node_end("implement", cost_usd=0.25)
    a.usage("claude", "sonnet")
    b.tool("gate", "t2", "pytest", ToolResult(done=True, ok=False, exit_=1))
    c.node_start("gate")
    c.node_end("gate", ok=False)
    c.finish("failed", "gate")
    model = ReadModel(repo, slots=lease_slots(repo, ("slot-1", "slot-2", "slot-3")), thresholds=Thresholds(60, 180))
    model.refresh()
    return model, clock


def test_the_snapshot_of_several_runs_is_what_the_page_reads(tmp_path: Path) -> None:
    model, clock = _played(tmp_path)
    snap = model.snapshot_tree(clock.now + 5)
    assert snap["cards"]
    jsonschema.validate(snap, snapshot_schema())


def test_a_snapshot_with_a_flagged_card_is_what_the_page_reads(tmp_path: Path) -> None:
    clock = CostClock()
    for n in range(3):
        finished_run(tmp_path, f"past-{n}", clock, 0.10)
    _run = running_run(tmp_path, "now", clock, 0.90)
    model = ReadModel(tmp_path, slots=lease_slots(tmp_path, ("slot-1", "slot-4")))
    model.refresh()
    snap = model.snapshot_tree(clock.now + 5)
    assert "costFlag" in card(snap, "now")
    jsonschema.validate(snap, snapshot_schema())


def test_every_event_line_the_runs_wrote_is_what_the_page_follows(tmp_path: Path) -> None:
    _played(tmp_path)
    files = sorted((tmp_path / ".yose" / "events").glob("*.jsonl"))
    assert files
    lines = [json.loads(line) for f in files for line in f.read_text(encoding="utf-8").splitlines()]
    assert lines
    for line in lines:
        jsonschema.validate(line, event_schema())


def test_a_snapshot_that_drifts_from_the_contract_is_refused(tmp_path: Path) -> None:
    model, clock = _played(tmp_path)
    snap = dict(model.snapshot_tree(clock.now + 5))
    snap["cards"] = "none"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(snap, snapshot_schema())
