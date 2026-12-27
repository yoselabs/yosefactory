"""The read model: fake runs write what a runner writes, and the snapshot says only what those files say."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from yosefactory.serve.fake import FakeRun, lease_slots
from yosefactory.serve.hooks import RunRecord
from yosefactory.serve.intents import Inbox, IntentError
from yosefactory.serve.model import ReadModel, Thresholds

if TYPE_CHECKING:
    from pathlib import Path

T0 = 1_800_000_000.0
SLOTS = ("slot-1", "slot-2", "slot-3", "slot-4")


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        self.now += 1
        return self.now


def _model(repo: Path, **kw: object) -> ReadModel:
    return ReadModel(repo, slots=lease_slots(repo, SLOTS), thresholds=Thresholds(60, 180), **kw)  # type: ignore[arg-type]


def _by(rows: object, key: str = "id") -> dict[str, dict[str, object]]:
    assert isinstance(rows, list)
    return {str(r[key]): r for r in rows}


def test_three_runs_at_once_each_show_in_their_own_slot(tmp_path: Path) -> None:
    clock = Clock()
    a, b, c = (FakeRun(tmp_path, name, clock=clock) for name in ("run-a", "run-b", "run-c"))
    a.start("Add retry cap\nmore detail", "slot-1", budget_usd=2.0)
    b.start("Fix the parser", "slot-2")
    c.start("Lease check", "slot-3")
    a.node_start("implement", model="sonnet")
    a.usage("claude", "sonnet")
    b.node_start("implement", model="gpt-5")
    b.usage("codex", "gpt-5")
    a.tool("implement", "t1", "rg x", done=False)
    a.tool("implement", "t1", "rg x", done=True)
    a.tokens("implement", input_=3000, cached=2500, output=120, cache_write=300)
    a.node_end("implement", cost_usd=0.25)
    a.node_start("gate")
    b.tool("implement", "t1", "pytest", done=True, ok=False, exit_=1)

    model = _model(tmp_path)
    model.refresh()
    snap = model.snapshot(clock.now + 5)

    cards = _by(snap["cards"])
    assert cards["run-a"] == {
        "id": "run-a",
        "title": "Add retry cap",
        "lane": "gate",
        "cost": 0.25,
        "slot": "slot-1",
        "swim": "slot-1",
        "budgetUsd": 2.0,
    }
    assert (cards["run-b"]["lane"], cards["run-b"]["cost"]) == ("run", None)  # unknown spend is unknown, not zero
    floor = _by(snap["slots"])
    assert [floor[s]["state"] for s in SLOTS] == ["running", "running", "starting", "free"]
    assert (floor["slot-1"]["doing"], floor["slot-1"]["lane"], floor["slot-2"]["lane"]) == ("gate", "claude", "codex")
    assert floor["slot-1"]["ticket"] == {"id": "run-a", "title": "Add retry cap"}
    lanes = _by(snap["lanes"])
    assert lanes["claude"]["running"] == ["run-a"]
    assert lanes["codex"]["slots"] == ["slot-2"]
    assert lanes["claude"]["windowPct"] is None
    status = snap["statuses"]["run-a"]  # type: ignore[index]
    assert status["tokens"] == {"input": 200.0, "output": 120.0, "cacheRead": 2500.0, "cacheCreate": 300.0}
    assert status["context"] == {"used": None, "max": None}
    assert snap["statuses"]["run-b"]["commands"]["failed"] == 1  # type: ignore[index]
    assert snap["costs"][0] == {"run": "run-a", "spent": 0.25, "budgetUsd": 2.0}  # type: ignore[index]
    assert snap["needRuns"] == []
    json.dumps(snap)


def test_a_finished_run_frees_its_slot_and_a_dead_runner_is_not_shown_as_running(tmp_path: Path) -> None:
    clock = Clock()
    done, dead, failed = (FakeRun(tmp_path, name, clock=clock) for name in ("done", "dead", "failed"))
    for run, slot in ((done, "slot-1"), (dead, "slot-2"), (failed, "slot-3")):
        run.start(f"task {run.run}", slot)
        run.node_start("implement")
    done.node_end("implement")
    done.finish()
    dead.release()  # the process died: no verdict, nobody holds the slot
    failed.node_end("implement", ok=False, output="boom")
    failed.finish("failed", "implement")

    model = _model(tmp_path)
    model.refresh()
    snap = model.snapshot(clock.now)

    cards = _by(snap["cards"])
    assert [cards[r]["lane"] for r in ("done", "dead", "failed")] == ["done", "hold", "hold"]
    assert "slot" not in cards["done"]
    assert [s["state"] for s in snap["slots"]] == ["free"] * 4  # type: ignore[union-attr]
    needs = _by(snap["needRuns"])
    assert needs["dead"]["failedGate"] == "the runner is gone"
    assert needs["failed"]["failedGate"] == "implement"
    assert snap["runs"]["dead"]["interrupted"] is True  # type: ignore[index]
    assert model.live("dead") is False


def test_silence_reads_quiet_then_stuck_and_a_command_in_flight_earns_patience(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.node_start("implement")
    model = _model(tmp_path)
    model.refresh()
    last = clock.now
    assert [model.snapshot(last + s)["runs"]["r"]["health"] for s in (10, 70, 200)] == ["working", "quiet", "stuck"]  # type: ignore[index]
    stuck = model.snapshot(last + 200)
    assert stuck["slots"][0]["state"] == "stuck"  # type: ignore[index]
    assert stuck["needRuns"][0]["health"] == "stuck"  # type: ignore[index]
    run.tool("implement", "t1", "just test", done=False)
    model.refresh()
    assert model.snapshot(clock.now + 200)["runs"]["r"]["health"] == "quiet"  # type: ignore[index]


def test_a_question_stays_open_until_the_runner_confirms_the_answer(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.node_start("gate")
    run.record.ask("q1", "Merge?", ["Approve", "Reject"], kind="gate")
    model, inbox = _model(tmp_path), Inbox(tmp_path)
    model.refresh()
    snap = model.snapshot(clock.now)
    assert snap["questions"] == [
        {"id": "q1", "run": "r", "prompt": "Merge?", "options": ["Approve", "Reject"], "kind": "gate", "since": clock.now}
    ]
    assert (snap["cards"][0]["lane"], snap["slots"][0]["state"]) == ("hold", "held")  # type: ignore[index]

    intent, new = inbox.submit({"run": "r", "kind": "answer", "question": "q1", "value": "Approve"}, model)
    model.refresh()
    snap = model.snapshot(clock.now)
    assert new
    assert "answer" not in snap["questions"][0]  # type: ignore[index]  # the UI said it; the runner has not
    assert [(i["id"], i["state"]) for i in snap["intents"]] == [(intent.id, "pending")]  # type: ignore[union-attr]
    assert inbox.submit({"run": "r", "kind": "answer", "question": "q1", "value": "Approve"}, model) == (intent, False)

    assert RunRecord(tmp_path, "r", clock=clock).answer("q1") == "Approve"
    model.refresh()
    snap = model.snapshot(clock.now)
    assert snap["questions"][0]["answer"] == "Approve"  # type: ignore[index]
    assert snap["intents"][0]["state"] == "applied"  # type: ignore[index]
    assert snap["cards"][0]["lane"] == "gate"  # type: ignore[index]


def test_an_exhausted_license_is_locked_until_its_reset(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.usage("codex", "gpt-5", state="failed", exhaustion="window_exhausted", window="five_hour", resets_at=T0 + 900)
    model = _model(tmp_path)
    model.refresh()
    lane = model.snapshot(T0 + 60)["lanes"][0]  # type: ignore[index]
    assert (lane["state"], lane["lockedUntil"], lane["windowLabel"]) == ("locked", T0 + 900, "five hour")
    assert model.snapshot(T0 + 901)["lanes"][0]["state"] == "ok"  # type: ignore[index]


def test_torn_lines_wait_a_replaced_file_is_read_again_and_the_tracker_names_the_ticket(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("plain task", "slot-1")
    events = tmp_path / ".yose" / "events" / "r.jsonl"
    with events.open("a", encoding="utf-8") as stream:
        stream.write('not json\n{"at": 1, "type": "tool", "te')
    ticket: dict[str, object] = {"id": "yef.2", "title": "From the tracker", "status": "open", "description": "d", "acceptance": []}

    def tracker(run: str) -> dict[str, object] | None:
        return ticket if run == "r" else None

    model = _model(tmp_path, tracker=tracker)
    model.refresh()
    snap = model.snapshot(clock.now)
    assert snap["statuses"]["r"]["commands"]["total"] == 0  # type: ignore[index]
    assert (snap["cards"][0]["title"], snap["tickets"]["r"]) == ("From the tracker", ticket)  # type: ignore[index]
    assert model.events("r", 0)["offset"] != events.stat().st_size  # the half line is left for the next read

    events.write_text('{"at": 5, "type": "run", "state": "start", "task": "new"}\n', encoding="utf-8")
    model.refresh()
    assert model.snapshot(clock.now)["tickets"]["r"] == ticket  # type: ignore[index]
    assert model.run("r").task == "new"  # type: ignore[union-attr]
    assert [e["fingerprint"]["stage"] for e in model.journal("r")] == ["__slot__"]  # type: ignore[index]
    assert model.newest() == "r"


def test_nothing_written_yet_is_an_empty_board(tmp_path: Path) -> None:
    model = ReadModel(tmp_path)
    model.refresh()
    snap = model.snapshot(T0)
    assert (snap["cards"], snap["slots"], snap["lanes"], snap["intents"]) == ([], [], [], [])
    assert not (tmp_path / ".yose").exists()  # reading creates nothing


def test_a_run_resumed_in_a_slot_another_run_used_since_is_the_one_shown_running(tmp_path: Path) -> None:
    clock = Clock()
    a, b = FakeRun(tmp_path, "a", clock=clock), FakeRun(tmp_path, "b", clock=clock)
    a.start("first", "slot-1")
    a.release()  # a dies
    b.start("second", "slot-1")
    b.finish()
    a.record.start(task="first", workflow="w.yaml", base="origin/main", budget_usd=None)  # resumed: no new slot entry
    held = lease_slots(tmp_path, ("slot-1",))
    model = ReadModel(tmp_path, slots=lambda: [row.__class__("slot-1", "leased") for row in held()])
    model.refresh()
    snap = model.snapshot(clock.now)
    assert (snap["runs"]["a"]["state"], snap["runs"]["b"]["state"]) == ("running", "done")  # type: ignore[index]
    assert snap["slots"][0]["ticket"]["id"] == "a"  # type: ignore[index]
    assert model.live("a")


def test_a_question_asked_again_is_open_again(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    model, inbox = _model(tmp_path), Inbox(tmp_path)
    for _ in range(2):
        run.record.ask("q", "Again?", ["yes", "no"])
        model.refresh()
        assert model.open_questions("r") == {"q": ["yes", "no"]}
        inbox.submit({"run": "r", "kind": "answer", "question": "q", "value": "yes"}, model)
        assert run.record.answer("q") == "yes"
        model.refresh()
        assert model.open_questions("r") == {}


def test_a_line_with_a_value_of_the_wrong_kind_is_skipped_and_the_rest_still_counts(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    events = tmp_path / ".yose" / "events" / "r.jsonl"
    with events.open("a", encoding="utf-8") as stream:
        stream.write('{"at": 5, "type": "node", "state": "start", "node": "n", "attempt": 1e999}\n')
        stream.write('{"at": NaN, "type": "end", "cost_usd": NaN}\n')
    run.finish("done")
    model = _model(tmp_path)
    model.refresh()
    snap = model.snapshot(clock.now)
    assert snap["runs"]["r"]["state"] == "done"  # type: ignore[index]
    assert snap["costs"][0]["spent"] is None  # type: ignore[index]
    json.dumps(snap, allow_nan=False)


def test_a_different_answer_while_one_waits_is_refused_not_dropped(tmp_path: Path) -> None:
    run = FakeRun(tmp_path, "r")
    run.start("t", "slot-1")
    run.record.ask("q", "Which?", ["a", "b"])
    model, inbox = _model(tmp_path), Inbox(tmp_path)
    inbox.submit({"run": "r", "kind": "answer", "question": "q", "value": "a"}, model)
    with pytest.raises(IntentError) as refused:
        inbox.submit({"run": "r", "kind": "answer", "question": "q", "value": "b"}, model)
    assert refused.value.status == 409
