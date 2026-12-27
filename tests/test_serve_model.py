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


def test_stages_follow_the_plan_with_time_cost_and_retries(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1", steps=["fix", "check", "publish"])
    run.node_start("fix", model="sonnet")
    run.node_end("fix", cost_usd=0.5)
    run.node_start("check")
    run.node_end("check", ok=False, output="red")
    run.node_start("fix", 2, model="sonnet")
    model = _model(tmp_path)
    model.refresh()
    stages = model.snapshot(clock.now + 10)["stages"]["r"]  # type: ignore[index]
    assert [(s["id"], s["state"], s["attempts"]) for s in stages] == [
        ("fix", "running", 2),
        ("check", "back", 1),
        ("publish", "pending", 0),
    ]
    assert (stages[0]["label"], stages[0]["cost"], stages[1]["fails"]) == ("Fix", 0.5, 1)
    assert stages[0]["ms"] > 10_000  # the attempt in flight counts up to now


def test_a_run_waiting_for_quota_is_a_wait_not_a_failure(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1")
    run.usage("claude-max", "opus", exhaustion="window_exhausted", resets_at=T0 + 3000)
    run._event("node", node="fix", attempt=1, state="start")
    run._event("node", node="fix", attempt=1, state="waiting", until=T0 + 3000)
    run.finish("waiting", "fix")
    model = _model(tmp_path)
    model.refresh()
    snap = model.snapshot(clock.now)
    assert snap["waitingRuns"] == [{"run": "r", "wakeAt": T0 + 3000, "plan": "claude-max", "node": "fix"}]
    assert (snap["cards"][0]["lane"], snap["needRuns"]) == ("hold", [])  # type: ignore[index]
    assert snap["stages"]["r"][0]["attempts"] == 0  # type: ignore[index]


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
    snap = model.snapshot(T0 + 10)
    landing = snap["landing"]
    assert (landing["enabled"], landing["target"]) == (True, "main")  # type: ignore[index]
    assert [(i["pr"], i["state"]) for i in landing["items"]] == [(6, "undone"), (9, "sent_back"), (8, "held"), (7, "landed")]  # type: ignore[index]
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
    with pytest.raises(IntentError):  # nothing in the factory lifts a hold: there is no intent to send
        Inbox(tmp_path).submit({"run": "", "kind": "approve", "question": "land-8"}, model)

    github["merged"], github["state"] = True, "closed"
    model.refresh()
    snap = model.snapshot(T0 + 20)
    assert snap["questions"] == []
    assert next(i for i in snap["landing"]["items"] if i["pr"] == 8)["state"] == "landed"  # type: ignore[index]


def test_the_trials_of_a_case_are_listed_for_comparison(tmp_path: Path) -> None:
    clock = Clock()
    trials = tmp_path / ".yose" / "cases" / "abc123" / "trials"
    trials.mkdir(parents=True)
    (trials.parent / "case.json").write_text(json.dumps({"id": "abc123", "task": "Fix retry backoff\nmore"}), encoding="utf-8")
    for number, ok in ((1, True), (2, False)):
        (trials / f"{number:03d}.json").write_text("{}", encoding="utf-8")
        run = FakeRun(tmp_path, f"case-abc123-t{number:03d}", clock=clock)
        run.start("Fix retry backoff", f"slot-{number}", workflow=f"/w/flow-{number}.yaml", steps=["change", "verify"])
        run.node_start("change", model="sonnet")
        run.tokens("change", input_=1000, cached=0, output=10)
        run.node_end("change", cost_usd=0.4)
        run.node_start("verify")
        run.node_end("verify", ok=ok)
        run.finish("done" if ok else "failed", "" if ok else "verify")
    model = _model(tmp_path)
    model.refresh()
    (case,) = model.snapshot(clock.now)["cases"]  # type: ignore[misc]
    assert (case["caseId"], case["title"]) == ("abc123", "Fix retry backoff")
    a, b = case["trials"]
    assert (a["id"], a["n"], a["workflow"], a["outcome"], a["costUsd"], a["freshTokens"]) == (
        "case-abc123-t001",
        1,
        "flow-1",
        "landed",
        0.4,
        1000.0,
    )
    assert (b["outcome"], b["failedAt"], [s["state"] for s in b["stages"]]) == ("failed", "Verify", ["ok", "failed"])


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
    snap = model.snapshot()
    assert snap["loop"]["tickets"][0]["ticket"] == "yef.1"  # type: ignore[index]
    assert [lane["id"] for lane in snap["lanes"]] == ["claude"]  # type: ignore[union-attr]
    assert ReadModel(tmp_path / "empty").snapshot()["loop"] is None


def _finished(repo: Path, run: str, clock: Clock, plan: dict[str, object]) -> None:
    done = FakeRun(repo, run, clock=clock)
    done.start("t", "slot-2", steps=["fix", "check"], plan=plan)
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
    run.start("fix the bug", "slot-1", steps=["fix", "check", "publish"], plan=plan)
    run.node_start("fix")
    run.tokens("fix", input_=500, cached=0, output=5)
    run.node_end("fix")
    run.node_start("check")
    run.node_end("check", ok=False)
    run.node_start("fix", 2)
    model = _model(tmp_path)
    model.refresh()
    line = _by(model.snapshot(clock.now + 5)["runLines"])["r"]
    assert line["workflow"] == {
        "name": "bugfix",
        "version": 3,
        "isDefault": False,
        "hash": "abc",
        "stages": [{"id": "fix", "label": "Fix"}, {"id": "check", "label": "Check"}, {"id": "publish", "label": "Publish"}],
    }
    position = line["position"]
    assert isinstance(position, dict)
    assert (position["stop"], position["stage"], position["attempt"], position["wentBack"], position["done"]) == (
        "stage",
        "fix",
        2,
        1,
        ["fix"],
    )
    used = line["stagesUsed"]
    assert isinstance(used, list)
    assert [(u["stage"], u["attempt"], u["state"]) for u in used] == [("fix", 1, "ok"), ("check", 1, "failed"), ("fix", 2, "running")]
    assert (line["freshTokens"], line["slot"], line["warnings"]) == (500, "slot-1", [])
    assert "baseline" not in line  # four finished runs of this version: too few, so no usual is sent
    assert "expectedEndAt" not in line

    _finished(tmp_path, "old-4", clock, plan)
    _finished(tmp_path, "other", clock, {"name": "bugfix", "version": 4, "digest": "def"})  # another version never counts
    model.refresh()
    line = _by(model.snapshot(clock.now + 5)["runLines"])["r"]
    usual = line["baseline"]
    assert isinstance(usual, dict)
    assert (usual["basis"], usual["n"], usual["fromVersion"]) == ("version", 5, 3)
    assert usual["run"]["freshTokens"] == {"p50": 1000, "p90": 1000}
    assert set(usual["run"]["activeSec"]) == {"p50", "p90"}
    assert "expectedEndAt" in line


def test_a_step_off_the_branch_the_run_took_is_skipped_not_passed(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1", steps=["triage", "small", "big"])
    run.node_start("triage")
    run.node_end("triage")
    run._event("node", node="small", attempt=0, state="skipped")
    run.node_start("big")
    model = _model(tmp_path)
    model.refresh()
    snap = model.snapshot(clock.now + 1)
    assert [(s["id"], s["state"]) for s in snap["stages"]["r"]] == [("triage", "done"), ("small", "skipped"), ("big", "running")]  # type: ignore[index]
    line = _by(snap["runLines"])["r"]
    assert [(u["stage"], u["state"]) for u in line["stagesUsed"]] == [("triage", "ok"), ("small", "skipped"), ("big", "running")]  # type: ignore[union-attr]
    assert line["position"]["stage"] == "big"  # type: ignore[index]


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
    run.start("t", "slot-1", steps=["fix"])
    run.node_start("fix")
    found = _warnings("r")

    def scan(_now: float) -> dict[str, object]:
        return found

    model = _model(tmp_path, warnings=scan)
    inbox = Inbox(tmp_path)
    model.refresh()
    snap = model.snapshot(clock.now)
    assert snap["warnings"] == found["warnings"]
    assert _by(snap["runLines"])["r"]["warnings"] == ["r:slow"]

    with pytest.raises(IntentError) as gone:
        inbox.submit({"kind": "dismiss_warning", "id": "nope"}, model)
    assert gone.value.status == 404
    with pytest.raises(IntentError) as odd:
        inbox.submit({"kind": "confirm_warning", "id": "r:slow", "action": "park"}, model)
    assert odd.value.status == 400

    inbox.submit({"kind": "dismiss_warning", "id": "pre:disk"}, model)  # a preflight warning belongs to no run
    inbox.submit({"kind": "confirm_warning", "id": "r:slow", "action": "stop"}, model)
    model.refresh()
    snap = model.snapshot(clock.now)
    marked = _by(snap["warnings"])
    assert marked["pre:disk"]["dismissed"]["verdict"] == "expected"  # type: ignore[index]
    assert (marked["r:slow"]["dismissed"]["verdict"], marked["r:slow"]["dismissed"]["action"]) == ("real", "stop")  # type: ignore[index]
    states = {(i["kind"], i["state"]) for i in snap["intents"]}  # type: ignore[union-attr]
    assert states == {
        ("dismiss_warning", "applied"),
        ("confirm_warning", "applied"),
        ("stop", "pending"),
    }  # the stop still waits for the runner


def test_a_finished_run_drops_its_warnings_and_a_run_waiting_on_a_question_is_blocked_not_working(tmp_path: Path) -> None:
    clock = Clock()
    run = FakeRun(tmp_path, "r", clock=clock)
    run.start("t", "slot-1", steps=["fix"])
    run.node_start("fix")
    run.record.ask("fix#1", "Which?", ["a", "b"], node="fix")
    found = _warnings("r")

    def scan(_now: float) -> dict[str, object]:
        return found

    model = _model(tmp_path, warnings=scan)
    model.refresh()
    snap = model.snapshot(clock.now + 1)
    status = snap["statuses"]["r"]  # type: ignore[index]
    assert (status["state"], status["health"]) == ("hold", "blocked")
    assert set(_by(snap["warnings"])) == {"r:slow", "pre:disk"}

    run.node_end("fix")
    run.finish()
    run.release()
    model.refresh()
    snap = model.snapshot(clock.now + 1)
    assert set(_by(snap["warnings"])) == {"pre:disk"}  # the detector still reports it, the run is over
    assert _by(snap["runLines"])["r"]["warnings"] == []
    assert snap["statuses"]["r"]["health"] == "done"  # type: ignore[index]
    with pytest.raises(IntentError):
        Inbox(tmp_path).submit({"kind": "dismiss_warning", "id": "r:slow"}, model)
