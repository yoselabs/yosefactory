from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from yosefactory.serve.fake import FakeRun, ToolResult, Workflow, lease_slots
from yosefactory.serve.hooks import RunRecord, StartOptions
from yosefactory.serve.intents import Inbox, IntentError, append_line
from yosefactory.serve.model import ReadModel, Thresholds

if TYPE_CHECKING:
    from collections.abc import Callable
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


def object_dict(value: object) -> dict[str, object]:
    assert isinstance(value, dict), f"Expected an object, got {type(value).__name__}"
    entries: dict[str, object] = value
    assert all(isinstance(key, str) for key in entries), "Expected string keys"
    return entries


def object_list(value: object) -> list[object]:
    assert isinstance(value, list), f"Expected a list, got {type(value).__name__}"
    entries: list[object] = value
    return entries


def object_rows(value: object) -> list[dict[str, object]]:
    return [object_dict(item) for item in object_list(value)]


def _model(
    repo: Path,
    *,
    tracker: Callable[[str], dict[str, object] | None] | None = None,
    warnings: Callable[[float], dict[str, object]] | None = None,
) -> ReadModel:
    return ReadModel(repo, slots=lease_slots(repo, SLOTS), thresholds=Thresholds(60, 180), tracker=tracker, warnings=warnings)


def _by(rows: object, key: str = "id") -> dict[str, dict[str, object]]:
    return {str(r[key]): r for r in object_rows(rows)}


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
    a.tool("implement", "t1", "rg x", ToolResult(done=False))
    a.tool("implement", "t1", "rg x", ToolResult(done=True))
    a.tokens("implement", input_=3000, cached=2500, output=120, cache_write=300)
    a.node_end("implement", cost_usd=0.25)
    a.node_start("gate")
    b.tool("implement", "t1", "pytest", ToolResult(done=True, ok=False, exit_=1))

    model = _model(tmp_path)
    model.refresh()
    snap = model.snapshot_tree(clock.now + 5)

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
    assert (object_dict(cards["run-b"])["lane"], object_dict(cards["run-b"])["cost"]) == ("run", None), "unknown spend is unknown, not zero"
    floor = _by(snap["slots"])
    assert [floor[s]["state"] for s in SLOTS] == ["running", "running", "starting", "free"]
    assert (floor["slot-1"]["doing"], floor["slot-1"]["lane"], floor["slot-2"]["lane"]) == ("gate", "claude", "codex")
    assert floor["slot-1"]["ticket"] == {"id": "run-a", "title": "Add retry cap"}
    lanes = _by(snap["lanes"])
    assert lanes["claude"]["running"] == ["run-a"]
    assert lanes["codex"]["slots"] == ["slot-2"]
    assert lanes["claude"]["windowPct"] is None
    status = object_dict(object_dict(snap["statuses"])["run-a"])
    assert status["tokens"] == {"input": 200.0, "output": 120.0, "cacheRead": 2500.0, "cacheCreate": 300.0}
    assert status["context"] == {"used": None, "max": None}
    assert object_dict(object_dict(object_dict(snap["statuses"])["run-b"])["commands"])["failed"] == 1
    assert object_rows(snap["costs"])[0] == {"run": "run-a", "spent": 0.25, "budgetUsd": 2.0}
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
    dead.release()
    failed.node_end("implement", ok=False, output="boom")
    failed.finish("failed", "implement")

    model = _model(tmp_path)
    model.refresh()
    snap = model.snapshot_tree(clock.now)

    cards = _by(snap["cards"])
    assert [cards[r]["lane"] for r in ("done", "dead", "failed")] == ["done", "hold", "hold"]
    assert "slot" not in cards["done"]
    assert [s["state"] for s in object_rows(snap["slots"])] == ["free"] * 4
    needs = _by(snap["needRuns"])
    assert needs["dead"]["failedGate"] == "the runner is gone"
    assert needs["failed"]["failedGate"] == "implement"
    assert object_dict(object_dict(snap["runs"])["dead"])["interrupted"] is True
    assert model.live("dead") is False


def test_silence_reads_quiet_then_stuck_and_a_command_in_flight_earns_patience(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.node_start("implement")
    model = _model(tmp_path)
    model.refresh()
    last = clock.now
    assert [object_dict(object_dict(model.snapshot_tree(last + s)["runs"])["r"])["health"] for s in (10, 70, 200)] == [
        "working",
        "quiet",
        "stuck",
    ]
    stuck = model.snapshot_tree(last + 200)
    assert object_dict(object_rows(stuck["slots"])[0])["state"] == "stuck"
    assert object_dict(object_rows(stuck["needRuns"])[0])["health"] == "stuck"
    run.tool("implement", "t1", "just test", ToolResult(done=False))
    model.refresh()
    assert object_dict(object_dict(model.snapshot_tree(clock.now + 200)["runs"])["r"])["health"] == "quiet"


def test_a_question_stays_open_until_the_runner_confirms_the_answer(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.node_start("gate")
    run.record.ask("q1", "Merge?", ["Approve", "Reject"], kind="gate")
    model, inbox = _model(tmp_path), Inbox(tmp_path)
    model.refresh()
    snap = model.snapshot_tree(clock.now)
    assert snap["questions"] == [
        {
            "id": "q1",
            "run": "r",
            "prompt": "Merge?",
            "options": ["Approve", "Reject"],
            "kind": "gate",
            "since": clock.now,
            "freeText": False,
        }
    ]
    assert (object_dict(object_rows(snap["cards"])[0])["lane"], object_dict(object_rows(snap["slots"])[0])["state"]) == ("hold", "held")

    intent, new = inbox.submit({"run": "r", "kind": "answer", "question": "q1", "value": "Reject"}, model)
    model.refresh()
    snap = model.snapshot_tree(clock.now)
    assert new
    assert "answer" not in object_rows(snap["questions"])[0], "the UI said it; the runner has not"
    assert [(i["id"], i["state"]) for i in object_rows(snap["intents"])] == [(intent.id, "pending")]
    assert inbox.submit({"run": "r", "kind": "answer", "question": "q1", "value": "Reject"}, model) == (intent, False)

    assert RunRecord(tmp_path, "r", clock=clock).answer("q1") == "Reject"
    model.refresh()
    snap = model.snapshot_tree(clock.now)
    assert object_dict(object_rows(snap["questions"])[0])["answer"] == "Reject"
    assert object_dict(object_rows(snap["intents"])[0])["state"] == "applied"
    assert object_dict(object_rows(snap["cards"])[0])["lane"] == "gate"


def test_an_exhausted_license_is_locked_until_its_reset(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.usage("codex", "gpt-5", state="failed", exhaustion="window_exhausted", window="five_hour", resets_at=T0 + 900)
    model = _model(tmp_path)
    model.refresh()
    lane = object_rows(model.snapshot_tree(T0 + 60)["lanes"])[0]
    assert (lane["state"], lane["lockedUntil"], lane["windowLabel"]) == ("locked", T0 + 900, "five hour")
    assert object_dict(object_rows(model.snapshot_tree(T0 + 901)["lanes"])[0])["state"] == "ok"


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
    snap = model.snapshot_tree(clock.now)
    assert object_dict(object_dict(object_dict(snap["statuses"])["r"])["commands"])["total"] == 0
    assert (object_dict(object_rows(snap["cards"])[0])["title"], object_dict(snap["tickets"])["r"]) == ("From the tracker", ticket)
    assert model.events("r", 0)["offset"] != events.stat().st_size, "the half line is left for the next read"

    events.write_text('{"at": 5, "type": "run", "state": "start", "task": "new"}\n', encoding="utf-8")
    model.refresh()
    assert object_dict(model.snapshot_tree(clock.now)["tickets"])["r"] == ticket
    refreshed = model.run("r")
    assert refreshed is not None
    assert refreshed.task == "new"
    assert [object_dict(e["fingerprint"])["stage"] for e in model.journal("r")] == ["__slot__"]
    assert model.newest() == "r"


def test_nothing_written_yet_is_an_empty_board(tmp_path: Path) -> None:
    model = ReadModel(tmp_path)
    model.refresh()
    snap = model.snapshot_tree(T0)
    assert (snap["cards"], snap["slots"], snap["lanes"], snap["intents"]) == ([], [], [], [])
    assert not (tmp_path / ".yose").exists(), "reading creates nothing"


def test_a_run_resumed_in_a_slot_another_run_used_since_is_the_one_shown_running(tmp_path: Path) -> None:
    clock = Clock()
    a, b = FakeRun(tmp_path, "a", clock=clock), FakeRun(tmp_path, "b", clock=clock)
    a.start("first", "slot-1")
    a.release()
    b.start("second", "slot-1")
    b.finish()
    a.record.start(StartOptions(task="first", workflow="w.yaml", base="origin/main", budget_usd=None))
    held = lease_slots(tmp_path, ("slot-1",))
    model = ReadModel(tmp_path, slots=lambda: [row.__class__("slot-1", "leased") for row in held()])
    model.refresh()
    snap = model.snapshot_tree(clock.now)
    assert (object_dict(object_dict(snap["runs"])["a"])["state"], object_dict(object_dict(snap["runs"])["b"])["state"]) == (
        "running",
        "done",
    )
    assert object_dict(object_dict(object_rows(snap["slots"])[0])["ticket"])["id"] == "a"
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
    snap = model.snapshot_tree(clock.now)
    assert object_dict(object_dict(snap["runs"])["r"])["state"] == "done"
    assert object_dict(object_rows(snap["costs"])[0])["spent"] is None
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


def test_stages_follow_the_plan_with_time_cost_and_retries(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1", workflow=Workflow(steps=["fix", "check", "publish"]))
    run.node_start("fix", model="sonnet")
    run.node_end("fix", cost_usd=0.5)
    run.node_start("check")
    run.node_end("check", ok=False, output="red")
    run.node_start("fix", 2, model="sonnet")
    model = _model(tmp_path)
    model.refresh()
    stages = object_rows(object_dict(model.snapshot_tree(clock.now + 10)["stages"])["r"])
    assert [(s["id"], s["state"], s["attempts"]) for s in stages] == [
        ("fix", "running", 2),
        ("check", "back", 1),
        ("publish", "pending", 0),
    ]
    assert (object_dict(stages[0])["label"], object_dict(stages[0])["cost"], object_dict(stages[1])["fails"]) == ("Fix", 0.5, 1)
    elapsed = stages[0]["ms"]
    assert isinstance(elapsed, (int, float))
    assert elapsed > 10_000, "the attempt in flight counts up to now"


def test_a_run_waiting_for_quota_is_a_wait_not_a_failure(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.usage("claude-max", "opus", exhaustion="window_exhausted", resets_at=T0 + 3000)
    run.node_start("fix")
    append_line(
        tmp_path / ".yose" / "events" / "r.jsonl",
        {"at": clock(), "type": "node", "node": "fix", "attempt": 1, "state": "waiting", "until": T0 + 3000},
    )
    run.finish("waiting", "fix")
    model = _model(tmp_path)
    model.refresh()
    snap = model.snapshot_tree(clock.now)
    assert snap["waitingRuns"] == [{"run": "r", "wakeAt": T0 + 3000, "plan": "claude-max", "node": "fix"}]
    assert (object_dict(object_rows(snap["cards"])[0])["lane"], snap["needRuns"]) == ("hold", [])
    assert object_rows(object_dict(snap["stages"])["r"])[0]["attempts"] == 0


def test_a_held_landing_is_a_needs_you_item_with_its_github_address_until_github_says_merged(tmp_path: Path) -> None:
    log = tmp_path / ".yose" / "land.jsonl"
    log.parent.mkdir(parents=True)
    rows: list[dict[str, object]] = [
        {"at": T0, "state": "landed", "change": "#7", "head": "a" * 40, "sha": "b" * 40},
        {"at": T0 + 1, "state": "held", "change": "#8", "head": "c" * 40, "reasons": ["touches runner config"]},
        {"at": T0 + 2, "state": "red", "change": "#9", "head": "d" * 40, "detail": "3 tests failed"},
        {"at": T0 + 3, "state": "landed", "change": "#6", "head": "e" * 40, "sha": "f" * 40},
        {"at": T0 + 4, "state": "landed", "change": "undo ffffffffffff", "sha": "0" * 40},
        {"at": T0 + 5, "state": "off", "change": "#10"},
    ]
    log.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    (tmp_path / "yose.toml").write_text('[land]\nenabled = true\ntarget = "main"\n', encoding="utf-8")
    github: dict[str, object] = {"state": "open", "merged": False, "title": "Rename profile flag", "url": "https://github.com/o/r/pull/8"}
    model = ReadModel(tmp_path, pulls=lambda number: github if number == 8 else None)
    model.refresh()
    snap = model.snapshot_tree(T0 + 10)
    landing = object_dict(snap["landing"])
    assert (landing["enabled"], landing["target"]) == (True, "main")
    assert [(i["pr"], i["state"]) for i in object_rows(landing["items"])] == [(6, "undone"), (9, "sent_back"), (8, "held"), (7, "landed")]
    assert snap["questions"] == [
        {
            "id": "land-8",
            "run": "",
            "kind": "gate",
            "prompt": "Rename profile flag waits for you to merge it on GitHub (touches runner config).",
            "options": [],
            "since": T0 + 1,
            "url": "https://github.com/o/r/pull/8",
        }
    ]
    with pytest.raises(IntentError):
        Inbox(tmp_path).submit({"run": "", "kind": "approve", "question": "land-8"}, model)

    github["merged"], github["state"] = True, "closed"
    model.refresh()
    snap = model.snapshot_tree(T0 + 20)
    assert snap["questions"] == []
    assert next(i for i in object_rows(object_dict(snap["landing"])["items"]) if i["pr"] == 8)["state"] == "landed"


def test_the_trials_of_a_case_are_listed_for_comparison(tmp_path: Path) -> None:
    clock = Clock()
    trials = tmp_path / ".yose" / "cases" / "abc123" / "trials"
    trials.mkdir(parents=True)
    (trials.parent / "case.json").write_text(json.dumps({"id": "abc123", "task": "Fix retry backoff\nmore"}), encoding="utf-8")
    for number, ok in ((1, True), (2, False)):
        (trials / f"{number:03d}.json").write_text("{}", encoding="utf-8")
        run = FakeRun(tmp_path, f"case-abc123-t{number:03d}", clock=clock)
        run.start("Fix retry backoff", f"slot-{number}", workflow=Workflow(path=f"/w/flow-{number}.yaml", steps=["change", "verify"]))
        run.node_start("change", model="sonnet")
        run.tokens("change", input_=1000, cached=0, output=10)
        run.node_end("change", cost_usd=0.4)
        run.node_start("verify")
        run.node_end("verify", ok=ok)
        run.finish("done" if ok else "failed", "" if ok else "verify")
    model = _model(tmp_path)
    model.refresh()
    (case,) = object_rows(model.snapshot_tree(clock.now)["cases"])
    assert (case["caseId"], case["title"]) == ("abc123", "Fix retry backoff")
    a, b = object_rows(case["trials"])
    assert (a["id"], a["n"], a["workflow"], a["outcome"], a["costUsd"], a["freshTokens"]) == (
        "case-abc123-t001",
        1,
        "flow-1",
        "landed",
        0.4,
        1000.0,
    )
    assert (b["outcome"], b["failedAt"], [s["state"] for s in object_rows(b["stages"])]) == ("failed", "Verify", ["ok", "failed"])


def test_the_loops_status_file_is_passed_through_and_only_launch_rows_make_capacity_lanes(tmp_path: Path) -> None:
    run = FakeRun(tmp_path, "r")
    run.start("t", "slot-1")
    run.usage("claude", "sonnet")
    run.usage("", "", kind="run", state="done")
    status = tmp_path / ".yose" / "loop" / "status.json"
    status.parent.mkdir()
    status.write_text(json.dumps({"tripped": "", "tickets": [{"ticket": "yef.1", "state": "running", "run_id": "r"}]}), encoding="utf-8")
    model = ReadModel(tmp_path, ledger=tmp_path / ".yose" / "usage.jsonl")
    model.refresh()
    snap = model.snapshot_tree()
    assert object_rows(object_dict(snap["loop"])["tickets"])[0]["ticket"] == "yef.1"
    assert [lane["id"] for lane in object_rows(snap["lanes"])] == ["claude"]
    assert ReadModel(tmp_path / "empty").snapshot_tree()["loop"] is None


def _finished(repo: Path, run: str, clock: Clock, plan: dict[str, object]) -> None:
    done = FakeRun(repo, run, clock=clock)
    done.start("t", "slot-2", workflow=Workflow(steps=["fix", "check"], plan=plan))
    done.node_start("fix")
    done.tokens("fix", input_=1000, cached=0, output=10)
    done.node_end("fix")
    done.finish()
    done.release()


def test_a_run_line_says_where_the_run_is_and_has_a_usual_only_with_enough_history(tmp_path: Path) -> None:
    clock = Clock()
    plan: dict[str, object] = {"name": "bugfix", "version": 3, "digest": "abc"}
    for n in range(4):
        _finished(tmp_path, f"old-{n}", clock, plan)
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("fix the bug", "slot-1", workflow=Workflow(steps=["fix", "check", "publish"], plan=plan))
    run.node_start("fix")
    run.tokens("fix", input_=500, cached=0, output=5)
    run.node_end("fix")
    run.node_start("check")
    run.node_end("check", ok=False)
    run.node_start("fix", 2)
    model = _model(tmp_path)
    model.refresh()
    line = _by(model.snapshot_tree(clock.now + 5)["runLines"])["r"]
    assert line["workflow"] == {
        "name": "bugfix",
        "version": 3,
        "isDefault": False,
        "hash": "abc",
        "stages": [{"id": "fix", "label": "Fix"}, {"id": "check", "label": "Check"}, {"id": "publish", "label": "Publish"}],
    }
    position = object_dict(line["position"])
    assert isinstance(position, dict)
    assert (position["stop"], position["stage"], position["attempt"], position["wentBack"], position["done"]) == (
        "stage",
        "fix",
        2,
        1,
        ["fix"],
    )
    used = object_rows(line["stagesUsed"])
    assert isinstance(used, list)
    assert [(u["stage"], u["attempt"], u["state"]) for u in used] == [
        ("fix", 1, "ok"),
        ("check", 1, "failed"),
        ("fix", 2, "running"),
    ]
    assert (line["freshTokens"], line["slot"], line["warnings"]) == (500, "slot-1", [])
    assert "baseline" not in line, "four finished runs of this version: too few, so no usual is sent"
    assert "expectedEndAt" not in line

    _finished(tmp_path, "old-4", clock, plan)
    _finished(tmp_path, "other", clock, {"name": "bugfix", "version": 4, "digest": "def"})
    model.refresh()
    line = _by(model.snapshot_tree(clock.now + 5)["runLines"])["r"]
    usual = object_dict(line["baseline"])
    assert isinstance(usual, dict)
    assert (usual["basis"], usual["n"], usual["fromVersion"]) == ("version", 5, 3)
    assert object_dict(usual["run"])["freshTokens"] == {"p50": 1000, "p90": 1000}
    assert set(object_dict(object_dict(usual["run"])["activeSec"])) == {"p50", "p90"}
    assert "expectedEndAt" in line


def test_a_step_off_the_branch_the_run_took_is_skipped_not_passed(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1", workflow=Workflow(steps=["triage", "small", "big"]))
    run.node_start("triage")
    run.node_end("triage")
    append_line(
        tmp_path / ".yose" / "events" / "r.jsonl", {"at": clock(), "type": "node", "node": "small", "attempt": 0, "state": "skipped"}
    )
    run.node_start("big")
    model = _model(tmp_path)
    model.refresh()
    snap = model.snapshot_tree(clock.now + 1)
    assert [(s["id"], s["state"]) for s in object_rows(object_dict(snap["stages"])["r"])] == [
        ("triage", "done"),
        ("small", "skipped"),
        ("big", "running"),
    ]
    line = _by(snap["runLines"])["r"]
    assert [(u["stage"], u["state"]) for u in object_rows(line["stagesUsed"])] == [
        ("triage", "ok"),
        ("small", "skipped"),
        ("big", "running"),
    ]
    assert object_dict(line["position"])["stage"] == "big"


def _warnings(run: str) -> dict[str, object]:
    warning = {"id": f"{run}:slow", "code": "slow", "level": "warn", "run": run, "node": "fix", "at": T0, "title": "Slow", "detail": "d"}
    return {
        "at": T0,
        "warnings": [warning, {"id": "pre:disk", "code": "disk", "level": "notice", "run": "", "title": "Disk"}],
        "by_run": {run: [warning]},
    }


def test_warnings_pass_through_as_they_came_and_the_owners_word_marks_them(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1", workflow=Workflow(steps=["fix"]))
    run.node_start("fix")
    found = _warnings("r")

    def scan(_now: float) -> dict[str, object]:
        return found

    model = _model(tmp_path, warnings=scan)
    inbox = Inbox(tmp_path)
    model.refresh()
    snap = model.snapshot_tree(clock.now)
    given = _by(found["warnings"])
    for row in object_rows(snap["warnings"]):
        assert {k: row[k] for k in given[str(row["id"])]} == given[str(row["id"])], "every field the detector gave is kept"
    slow = _by(snap["warnings"])["r:slow"]
    assert (slow["kind"], slow["severity"], slow["scope"], slow["text"], slow["stage"]) == ("slow", "warn", "run", "Slow", "fix")
    assert slow["actions"] == ["stop", "retry"], "only what the server takes"
    assert _by(snap["warnings"])["pre:disk"]["kind"] == "preflight"
    assert object_dict(_by(snap["runLines"])["r"])["warnings"] == ["r:slow"]

    with pytest.raises(IntentError) as gone:
        inbox.submit({"kind": "dismiss_warning", "id": "nope"}, model)
    assert gone.value.status == 404
    with pytest.raises(IntentError) as odd:
        inbox.submit({"kind": "confirm_warning", "id": "r:slow", "action": "park"}, model)
    assert odd.value.status == 400

    inbox.submit({"kind": "dismiss_warning", "id": "pre:disk"}, model)
    inbox.submit({"kind": "confirm_warning", "id": "r:slow", "action": "stop"}, model)
    model.refresh()
    snap = model.snapshot_tree(clock.now)
    marked = _by(snap["warnings"])
    assert object_dict(marked["pre:disk"]["dismissed"])["verdict"] == "expected"
    assert (object_dict(marked["r:slow"]["dismissed"])["verdict"], object_dict(marked["r:slow"]["dismissed"])["action"]) == ("real", "stop")
    states = {(i["kind"], i["state"]) for i in object_rows(snap["intents"])}
    assert states == {
        ("dismiss_warning", "applied"),
        ("confirm_warning", "applied"),
        ("stop", "pending"),
    }


def test_a_finished_run_drops_its_warnings_and_a_run_waiting_on_a_question_is_blocked_not_working(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1", workflow=Workflow(steps=["fix"]))
    run.node_start("fix")
    run.record.ask("fix#1", "Which?", ["a", "b"], node="fix")
    found = _warnings("r")

    def scan(_now: float) -> dict[str, object]:
        return found

    model = _model(tmp_path, warnings=scan)
    model.refresh()
    snap = model.snapshot_tree(clock.now + 1)
    status = object_dict(object_dict(snap["statuses"])["r"])
    assert (status["state"], status["health"]) == ("hold", "blocked")
    assert set(_by(snap["warnings"])) == {"r:slow", "pre:disk"}

    run.node_end("fix")
    run.finish()
    run.release()
    model.refresh()
    snap = model.snapshot_tree(clock.now + 1)
    assert set(_by(snap["warnings"])) == {"pre:disk"}, "the detector still reports it, the run is over"
    assert object_dict(_by(snap["runLines"])["r"])["warnings"] == []
    assert object_dict(object_dict(snap["statuses"])["r"])["health"] == "done"
    with pytest.raises(IntentError):
        Inbox(tmp_path).submit({"kind": "dismiss_warning", "id": "r:slow"}, model)


def test_a_run_line_says_what_can_be_done_what_it_is_doing_and_what_stopping_costs(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.node_start("implement")
    append_line(
        tmp_path / ".yose" / "events" / "r.jsonl", {"at": clock(), "type": "assistant", "text": "I read\nthe   tests", "final": False}
    )
    model = _model(tmp_path)
    model.refresh()
    line = _by(model.snapshot_tree(clock.now)["runLines"])["r"]
    assert line["can"] == ["stop"]
    assert line["pool"] == tmp_path.name
    assert object_dict(line["doing"])["now"] == "Implement"
    assert object_dict(line["doing"])["said"] == "I read the tests"
    cost = object_dict(line["stopCost"])
    assert any("Implement" in str(x) for x in object_list(cost["loses"]))
    assert any("slot" in str(x) for x in object_list(cost["keeps"]))

    run.finish("failed", "implement")
    model.refresh()
    line = _by(model.snapshot_tree(clock.now)["runLines"])["r"]
    assert line["can"] == ["retry"]
    assert "doing" not in line
    assert "stopCost" not in line


def test_a_dismissed_warning_comes_back_when_it_grows_by_half_or_turns_bad(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.node_start("fix")
    seen: dict[str, object] = {
        "warnings": [{"id": "r:slow", "code": "slow", "level": "warn", "run": "r", "observed": 100.0, "expected": 60.0}]
    }
    model = _model(tmp_path, warnings=lambda _now: seen)
    model.refresh()
    Inbox(tmp_path).submit({"kind": "dismiss_warning", "id": "r:slow"}, model)

    def now() -> dict[str, object]:
        model.refresh()
        return _by(model.snapshot_tree(clock.now)["warnings"])["r:slow"]

    assert "dismissed" in now()
    seen["warnings"] = [{"id": "r:slow", "code": "slow", "level": "warn", "run": "r", "observed": 140.0, "expected": 60.0}]
    assert "dismissed" in now(), "40% more is still the thing you called expected"
    seen["warnings"] = [{"id": "r:slow", "code": "slow", "level": "warn", "run": "r", "observed": 150.0, "expected": 60.0}]
    assert "dismissed" not in now(), "half again: it warns again"
    seen["warnings"] = [{"id": "r:slow", "code": "tries", "level": "warn", "run": "r", "observed": 100.0}]
    assert "dismissed" not in now(), "it got worse in kind"


def test_each_plan_has_its_own_closures_and_one_plan_out_does_not_lock_the_other(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.usage("claude", "opus", harness="claude", state="failed", exhaustion="window_exhausted", window="seven_day", resets_at=T0 + 5000)
    run.usage("codex", "gpt-5", harness="codex", state="failed", exhaustion="window_exhausted", window="primary", resets_at=T0 + 900)
    model = _model(tmp_path)
    model.refresh()
    lanes = _by(model.snapshot_tree(T0 + 60)["lanes"])
    assert (lanes["claude"]["state"], lanes["claude"]["harness"]) == ("locked", "claude")
    assert (lanes["codex"]["state"], lanes["codex"]["harness"]) == ("locked", "codex")
    assert [w["resetsAt"] for w in object_rows(lanes["claude"]["windows"])] == [T0 + 5000]
    later = _by(model.snapshot_tree(T0 + 901)["lanes"])
    assert (later["codex"]["state"], later["claude"]["state"]) == ("ok", "locked"), "each plan comes back at its own reset"


def test_a_closure_of_one_model_is_a_model_window_not_a_locked_plan_and_credits_count(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.usage("claude", "opus", state="failed", exhaustion="window_exhausted", window="opus_week", resets_at=T0 + 900)
    run.usage("codex", "gpt-5", state="failed", exhaustion="usage_credits", resets_at=T0 + 900)
    model = _model(tmp_path)
    model.refresh()
    lanes = _by(model.snapshot_tree(T0 + 60)["lanes"])
    assert lanes["claude"]["state"] == "ok"
    assert object_rows(lanes["claude"]["windows"]) == [{"scope": "model", "model": "opus", "label": "opus week", "resetsAt": T0 + 900}]
    assert lanes["codex"]["state"] == "locked", "the router counts running out of credits; the page now does too"


def test_a_run_waiting_for_quota_says_which_plans_it_waits_on(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.node_start("fix")
    run.usage("claude", "opus")
    append_line(
        tmp_path / ".yose" / "events" / "r.jsonl",
        {"at": clock(), "type": "node", "node": "fix", "attempt": 1, "state": "waiting", "until": T0 + 900, "plans": ["claude", "codex"]},
    )
    append_line(tmp_path / ".yose" / "events" / "r.jsonl", {"at": clock(), "type": "run", "state": "end", "result": "waiting"})
    run.release()
    model = _model(tmp_path)
    model.refresh()
    wait = object_rows(model.snapshot_tree(clock.now)["waitingRuns"])[0]
    assert (wait["plans"], wait["plan"]) == (["claude", "codex"], "claude")


def test_a_plans_meters_show_only_what_the_harness_reported_and_not_after_the_reset(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.usage("claude", "opus", limits=[{"window": "five_hour", "used": 0.42, "resets_at": T0 + 900, "status": "allowed_warning"}])
    run.usage("codex", "gpt-5")
    model = _model(tmp_path)
    model.refresh()
    lanes = _by(model.snapshot_tree(T0 + 60)["lanes"])
    meter = object_rows(lanes["claude"]["meters"])
    assert [(m["window"], m["usedPct"], m["resetsAt"]) for m in meter] == [("five hour", 42.0, T0 + 900)]
    assert lanes["codex"]["meters"] == [], "nothing reported, nothing drawn"
    assert _by(model.snapshot_tree(T0 + 901)["lanes"])["claude"]["meters"] == []


def test_a_codex_plan_shows_the_figures_codex_gave_and_a_reset_window_drops_off(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.usage("codex", "gpt-5", harness="codex")
    codex: list[Row] = [{"window": "5 h", "usedPct": 61.0, "at": T0 - 30, "resetsAt": T0 + 900, "source": "codex"}]
    model = _model(tmp_path)
    model.codex = lambda: codex
    model.refresh()
    lane = _by(model.snapshot_tree(T0 + 60)["lanes"])["codex"]
    assert [(m["window"], m["usedPct"], m["at"]) for m in object_rows(lane["meters"])] == [("5 h", 61.0, T0 - 30)]
    assert _by(model.snapshot_tree(T0 + 901)["lanes"])["codex"]["meters"] == []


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
    first = {"type": "gate", "node": "gate", "attempt": 1, "done": False, "steps": [{"step": "lint", "state": "running", "lane": "light"}]}
    append_line(path, {"at": clock(), **first})
    final = {
        "type": "gate",
        "node": "gate",
        "attempt": 1,
        "done": True,
        "queue": {"state": "waiting", "for": "a heavy slot", "since": 5.0, "holder": {"who": "run-x\x00"}},
        "steps": [
            {"step": "test\x07", "state": "fail", "lane": "heavy", "seconds": 12.5, "slow": True, "tail": "x" * 9000, "why": "boom"},
            {"step": "lint", "state": "pass", "lane": "light", "seconds": 1.0, "usualSec": 1.2},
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
    assert object_dict(gate["queue"])["holder"] == {"who": "run-x"}
