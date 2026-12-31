from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from any_ticket_loop import Failed, Running

from tests.loop.test_restart import answer, ask
from yosefactory.feature.building.runner import FeatureRunner
from yosefactory.feature.ports import Item, Run, Status

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from yosefactory.feature.ports import Event


TASK = "F/T1"
ITEM = Item(TASK, "title", "it works", "body", (), ())
OLD_RUN = "F-T1-1"


@dataclass
class Builder:
    rows: list[Run] = field(default_factory=list)
    started: list[Item] = field(default_factory=list)

    def runs(self, _task: str, /) -> Sequence[Run]:
        return list(self.rows)

    def running(self) -> int:
        return 0

    def start(self, task: Item, _base: str, _notes: Sequence[str], /) -> Run:
        self.started.append(task)
        run = Run(task.key, len(self.rows) + 1, "running", run_id=f"F-T1-{len(self.rows) + 1}")
        self.rows.append(run)
        return run


class Integrator:
    def open_feature(self, feature: str, base: str, /) -> str:
        return f"{feature}{base}"

    def submit(self, feature: str, task: str, head: str, started_from: str, ref: str, /) -> None:
        return None

    def step(self) -> int:
        return 0

    def expose(self, feature: str, /) -> None:
        return None

    def events(self, feature: str, after: int = 0, /) -> Sequence[Event]:
        return []

    def status(self, feature: str, open_tasks: Sequence[str] = (), /) -> Status:
        return Status("abc")

    def pause(self, feature: str, /) -> None:
        return None

    def revert(self, feature: str, task: str, dependents: Sequence[str] = (), /) -> int:
        return 0


def rig(tmp_path: Path) -> tuple[FeatureRunner, Builder]:
    builder = Builder([Run(TASK, 1, "failed", run_id=OLD_RUN, changed="d1", report_ref="the workflow changed")])
    runner = FeatureRunner(tmp_path / "runner.json", "F", builder, Integrator(), lambda: [ITEM])
    runner.repo = tmp_path
    (tmp_path / "runner.json").write_text(json.dumps({"loop-run": {"task": TASK, "n": 1}}))
    return runner, builder


def test_a_changed_workflow_restarts_the_subtask_once_with_the_answer_and_does_not_count_as_a_failure(tmp_path: Path) -> None:
    runner, builder = rig(tmp_path)
    ask(tmp_path, OLD_RUN, "implement#1", "Which reading?")
    answer(tmp_path, OLD_RUN, "implement#1", "the narrow one")
    assert isinstance(runner.poll("loop-run"), Running)
    (started,) = builder.started
    assert "The owner answered: the narrow one" in started.body
    assert started.body.startswith("body")
    assert builder.rows[0].state == "failed", "the old run and its branch stay as they were"
    assert isinstance(runner.poll("loop-run"), Running), "polling the new run again starts nothing more"
    assert len(builder.started) == 1


def test_a_second_change_of_the_same_version_stops_with_the_reason_and_no_retry(tmp_path: Path) -> None:
    runner, builder = rig(tmp_path)
    runner.poll("loop-run")
    builder.rows[1] = replace(builder.rows[1], state="failed", changed="d1")
    outcome = runner.poll("loop-run")
    assert isinstance(outcome, Failed)
    assert outcome.retry is False
    assert "changed again after one automatic restart" in outcome.reason
    assert len(builder.started) == 1


def test_a_plain_failure_is_still_a_plain_failure(tmp_path: Path) -> None:
    runner, builder = rig(tmp_path)
    builder.rows[0] = replace(builder.rows[0], changed="", report_ref="red")
    assert isinstance(runner.poll("loop-run"), Failed)
    assert not builder.started
