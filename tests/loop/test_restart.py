from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import asdict
from typing import TYPE_CHECKING

import pytest
from any_pipeline import Entry, MemoryJournal, fingerprint

from tests.test_loop import Bench
from yosefactory.loop import carry
from yosefactory.loop.child import main as run_child
from yosefactory.loop.procs import Result
from yosefactory.resume import START_NODE, RunChangedError, WorkflowChangedError, check_workflow
from yosefactory.runner import recorded_slot
from yosefactory.serve.intents import Inbox, Intent, append_line

if TYPE_CHECKING:
    from pathlib import Path

OLD, NEW = "t-1-1", "t-1-2"


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    return Bench(tmp_path)


def ask(root: Path, run: str, question: str, prompt: str) -> None:
    append_line(root / ".yose" / "events" / f"{run}.jsonl", {"at": 1.0, "type": "question", "id": question, "text": prompt, "node": "n"})


def answer(root: Path, run: str, question: str, value: str) -> Intent:
    intent = Intent("i1", 2.0, run, "answer", question, value)
    append_line(Inbox(root).path, dict(asdict(intent)))
    return intent


def changed(bench: Bench, run: str, version: str = "d1") -> None:
    bench.launcher.end(run, "changed", detail=version)
    bench.tick()


def test_a_changed_workflow_starts_the_ticket_again_as_a_new_attempt_without_a_crash_or_a_backoff(bench: Bench) -> None:
    bench.add("alpha")
    bench.tick()
    changed(bench, OLD)
    work = bench.store.get("t-1")
    assert work is not None
    assert (work.state, work.attempt, work.crashes, work.launches, work.wait) == ("running", 2, 0, 1, "")
    assert bench.launcher.spawned == [(OLD, 1), (NEW, 1)]
    assert "t-1-2" in bench.launcher.specs[NEW][1]
    assert bench.tracker.ready("factory") == [], "the claim is kept: no other worker takes the ticket"
    assert not bench.tracker.tasks("factory")[0].closed
    assert bench.tracker.notes("t-1") == []


def test_one_automatic_restart_per_ticket_and_workflow_version_then_it_parks_with_the_reason(bench: Bench) -> None:
    bench.add("alpha")
    bench.tick()
    changed(bench, OLD)
    bench.tick()
    changed(bench, NEW)
    assert bench.state() == "parked"
    assert "changed again after one automatic restart" in bench.tracker.notes("t-1")[0]
    assert bench.store.meta("tripped") == "", "a changed workflow is not a failure streak"
    assert bench.launcher.spawned == [(OLD, 1), (NEW, 1)]


def test_another_workflow_version_is_another_restart(bench: Bench) -> None:
    bench.add("alpha")
    bench.tick()
    changed(bench, OLD, "d1")
    bench.tick()
    changed(bench, NEW, "d2")
    assert bench.launcher.spawned[-1] == ("t-1-3", 1)


def test_an_answer_already_given_goes_into_the_new_attempts_instructions_and_is_marked_carried(bench: Bench, tmp_path: Path) -> None:
    bench.add("alpha")
    bench.tick()
    ask(tmp_path, OLD, "implement#1", "Which of the two readings?")
    answer(tmp_path, OLD, "implement#1", "the narrow one")
    changed(bench, OLD)
    task = bench.launcher.specs[NEW][1][bench.launcher.specs[NEW][1].index("--task") + 1]
    assert task.startswith("alpha")
    assert "The owner was asked: Which of the two readings?" in task
    assert "The owner answered: the narrow one" in task
    assert Inbox(tmp_path).pending(OLD) == []


def test_an_unanswered_question_holds_the_new_attempt_until_the_answer_comes_and_then_carries_it(bench: Bench, tmp_path: Path) -> None:
    bench.add("alpha")
    bench.tick()
    ask(tmp_path, OLD, "implement#1", "Which of the two readings?")
    changed(bench, OLD)
    for _ in range(3):
        bench.tick(after=400)
    work = bench.store.get("t-1")
    assert work is not None
    assert (work.state, work.wait) == ("queued", "owner")
    assert bench.launcher.spawned == [(OLD, 1)], "nothing started on the new version without the answer"
    answer(tmp_path, OLD, "implement#1", "the wide one")
    bench.asked[OLD] = [("answer", "implement#1")]
    bench.tick()
    bench.tick()
    assert bench.launcher.spawned[-1] == (NEW, 1)
    assert "The owner answered: the wide one" in " ".join(bench.launcher.specs[NEW][1])


def test_the_old_run_is_not_touched_and_its_questions_are_read_only_from_its_records(tmp_path: Path) -> None:
    ask(tmp_path, OLD, "q", "Why?")
    assert carry.unanswered(tmp_path, OLD)
    answer(tmp_path, OLD, "q", "Because")
    assert not carry.unanswered(tmp_path, OLD)
    assert carry.instructions(tmp_path, "nothing-here") == ""


def test_only_a_changed_workflow_is_recognised_a_changed_task_is_still_just_refused() -> None:
    journal = MemoryJournal()
    fp = fingerprint(START_NODE, "", "run-1")
    asyncio.run(journal.append(Entry("run-1", fp, json.dumps({"plan": "d1", "task": "x"}), 1.0), guard=lambda: None))
    asyncio.run(check_workflow(journal, "run-1", "d1"))
    asyncio.run(check_workflow(journal, "run-2", "anything"))
    with pytest.raises(WorkflowChangedError) as seen:
        asyncio.run(check_workflow(journal, "run-1", "d2"))
    assert seen.value.digest == "d2"
    assert isinstance(seen.value, RunChangedError)
    assert asyncio.run(recorded_slot(journal, "run-1", "d1")) is None
    with pytest.raises(WorkflowChangedError):
        asyncio.run(recorded_slot(journal, "run-1", "d2"))


def test_a_refusal_for_a_changed_workflow_becomes_the_changed_result_with_its_version(tmp_path: Path) -> None:
    folder = tmp_path / "launch"
    folder.mkdir()
    stdout = json.dumps({"state": "refused", "kind": "WorkflowChangedError", "digest": "d2", "reason": "another workflow"})
    program = "import sys; sys.stdout.write(sys.argv[1]); sys.exit(2)"
    spec = {"run_id": "launch", "launch": 1, "leases": str(tmp_path / "leases"), "argv": [sys.executable, "-c", program, stdout]}
    (folder / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    assert run_child([str(folder)]) == 0
    result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    assert (result["state"], result["detail"]) == ("changed", "d2")
    assert Result(**{k: v for k, v in result.items() if k != "launch"}).state == "changed"
