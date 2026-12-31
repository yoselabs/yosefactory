from __future__ import annotations

import json
import os
import subprocess
import time
from socketserver import BaseServer
from typing import TYPE_CHECKING

import pytest
from any_workflow import Node, compile_plan, load
from sqlite_journal import SqliteJournal

from yosefactory import writers
from yosefactory.runner import Context, Outcome, RunRequest, run_plan
from yosefactory.serve import __main__ as cli
from yosefactory.serve.adapters import codex_meters, file_tracker, pool_slots, relaunch
from yosefactory.serve.fake import FakeRun, lease_slots
from yosefactory.serve.hooks import RunRecord, StartOptions, StoppedError, asking, stoppable
from yosefactory.serve.intents import Inbox, Intent
from yosefactory.serve.model import ReadModel
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from pathlib import Path

    from yosefactory.runner import RunResult

ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}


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


def _node(name: str) -> Node:
    workflow = f"schema: factory.workflow/2\nname: test\nversion: 1\nnodes:\n  - id: {name}\n    kind: agent\n    prompt: p.md\n"
    return compile_plan(load(workflow)).steps[0].node


def _model(repo: Path) -> ReadModel:
    model = ReadModel(repo, slots=lease_slots(repo, ("slot-1",)))
    model.refresh()
    return model


def test_a_stop_takes_effect_before_the_next_node_and_the_run_says_so(tmp_path: Path) -> None:
    fake = FakeRun(tmp_path, "r")
    fake.start("t", "slot-1")
    inbox = Inbox(tmp_path)
    ran: list[str] = []
    executors = stoppable({"shell": lambda node, ctx: ran.append(node.id) or Outcome(ok=True, output="")}, fake.record)
    ctx = Context("t", tmp_path, {}, "", 1, "r")
    node = _node("build")
    executors["shell"](node, ctx)
    inbox.submit({"run": "r", "kind": "stop"}, _model(tmp_path))
    with pytest.raises(StoppedError):
        executors["shell"](node, ctx)
    fake.release()
    assert ran == ["build"]
    assert inbox.pending("r") == []
    model = _model(tmp_path)
    snap = model.snapshot_tree()
    assert object_dict(object_rows(snap["intents"])[0])["state"] == "applied"
    assert object_dict(object_rows(snap["needRuns"])[0])["failedGate"] == "build · stopped by the owner"

    inbox.submit({"run": "r", "kind": "retry"}, model)
    RunRecord(tmp_path, "r").start(StartOptions(task="t", workflow="w.yaml", base="origin/main", budget_usd=None))
    assert [i["state"] for i in object_rows(_model(tmp_path).snapshot_tree()["intents"])] == ["applied", "applied"]


def test_a_stop_that_arrives_after_the_run_ended_is_rejected_by_the_next_start(tmp_path: Path) -> None:
    fake = FakeRun(tmp_path, "r")
    fake.start("t", "slot-1")
    Inbox(tmp_path).submit({"run": "r", "kind": "stop"}, _model(tmp_path))
    fake.release()
    fake.record.start(StartOptions(task="t", workflow="w.yaml", base="origin/main", budget_usd=1.0))
    intent = object_rows(_model(tmp_path).snapshot_tree()["intents"])[0]
    assert (intent["state"], intent["note"]) == ("rejected", "the run had already ended")


def test_the_real_pool_reports_free_leased_and_blocked_slots(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
        subprocess.run(("git", *args), cwd=tmp_path, check=True, capture_output=True, env=env)

    git("init", "-q", "-b", "main")
    (tmp_path / "a.txt").write_text("one", encoding="utf-8")
    git("add", "a.txt")
    git("commit", "-qm", "first")
    pool = Pool(tmp_path, ENV)
    pool.ensure(3, "HEAD")
    (tmp_path / ".yose" / "slots" / "slot-3" / "left.txt").write_text("x", encoding="utf-8")
    rows = pool_slots(tmp_path, every=0)
    with pool.acquire("HEAD", label="r"):
        assert [(r.name, r.state, r.files) for r in rows()] == [
            ("slot-1", "leased", ()),
            ("slot-2", "free", ()),
            ("slot-3", "blocked", ("left.txt",)),
        ]
        model = ReadModel(tmp_path, slots=rows)
        model.refresh()
        floor = object_rows(model.snapshot_tree()["slots"])
        assert [s["state"] for s in floor] == ["running", "free", "look"]
        assert object_dict(floor[2])["problems"] == 1


def test_a_ticket_file_names_the_ticket_and_a_bad_one_is_ignored(tmp_path: Path) -> None:
    folder = tmp_path / ".yose" / "tickets"
    folder.mkdir(parents=True)
    (folder / "r.json").write_text(json.dumps({"id": "yef.1", "title": "T"}), encoding="utf-8")
    (folder / "bad.json").write_text("{", encoding="utf-8")
    ticket = file_tracker(tmp_path)
    assert ticket("r") == {"id": "yef.1", "title": "T"}
    assert (ticket("bad"), ticket("missing"), ticket("../r")) == (None, None, None)


def test_a_retry_starts_the_run_again_with_what_its_record_says(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRun(tmp_path, "r")
    fake.start("the task", "slot-1", budget_usd=1.5)
    fake.finish("failed")
    started: list[list[str]] = []

    def popen(argv: list[str], **_: object) -> None:
        started.append(argv)

    monkeypatch.setattr(subprocess, "Popen", popen)
    launch = relaunch(tmp_path, _model(tmp_path))
    assert launch(Intent("i", 0.0, "r", "retry")) is True
    assert launch(Intent("j", 0.0, "unknown", "retry")) is False
    expected = ["run", "--workflow=workflows/fake.yaml", f"--repo={tmp_path}", "--task=the task", "--run-id=r"]
    assert all(a[1] == "-I" for a in started)
    assert [a[4:] for a in started] == [[*expected, "--base=origin/main", "--budget-usd=1.5"]]


def test_the_command_line_serves_until_interrupted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def interrupted(_self: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(BaseServer, "serve_forever", interrupted)
    assert cli.main([str(tmp_path), "--port", "0", "--allow-launch"]) == 0
    assert "http://127.0.0.1:" in capsys.readouterr().err


def test_a_stop_that_arrives_during_the_last_node_is_rejected_when_the_run_ends(tmp_path: Path) -> None:
    fake = FakeRun(tmp_path, "r")
    fake.start("t", "slot-1")
    Inbox(tmp_path).submit({"run": "r", "kind": "stop"}, _model(tmp_path))
    fake.finish("done")
    intent = object_rows(_model(tmp_path).snapshot_tree()["intents"])[0]
    assert (intent["state"], intent["note"]) == ("rejected", "the run ended first")


def _ctx(tmp_path: Path) -> Context:
    slot = tmp_path / ".yose" / "slots" / "slot-1"
    slot.mkdir(parents=True, exist_ok=True)
    return Context("t", slot, {}, "", 1, "r")


def test_a_node_asks_the_owner_the_run_waits_and_the_answer_reaches_the_node_when_it_runs_again(tmp_path: Path) -> None:
    fake = FakeRun(tmp_path, "r")
    fake.start("t", "slot-1")
    seen: list[str] = []

    def agent(_node: Node, ctx: Context) -> Outcome:
        seen.append(ctx.feedback)
        if "The owner answered" not in ctx.feedback:
            return Outcome(ok=True, output="Two ways to do it.\nASK-OWNER: Which sandbox profile?\nOPTIONS: strict | loose")
        return Outcome(ok=True, output="done with strict")

    executors = asking({"prompt": agent}, fake.record)
    node, ctx = _node("plan"), _ctx(tmp_path)
    first = executors["prompt"](node, ctx)
    assert first.wait_until is not None, "the runner ends the run as waiting: no journal entry, no lease held"
    assert executors["prompt"](node, ctx).wait_until is not None, "started again too early: the agent is not run a second time"
    assert len(seen) == 1
    model = _model(tmp_path)
    assert model.open_questions("r") == {"plan#1": ["strict", "loose"]}

    Inbox(tmp_path).submit({"run": "r", "kind": "answer", "question": "plan#1", "value": "strict"}, model)
    done = executors["prompt"](node, ctx)
    assert (done.ok, done.output, done.wait_until) == (True, "done with strict", None)
    assert seen[1] == "The owner was asked: Which sandbox profile?\nThe owner answered: strict"
    snap = _model(tmp_path).snapshot_tree()
    assert object_dict(object_rows(snap["questions"])[0])["answer"] == "strict"


def test_a_stop_while_a_node_runs_kills_what_the_node_started_and_ends_the_run_as_stopped(tmp_path: Path) -> None:
    fake = FakeRun(tmp_path, "r")
    fake.start("t", "slot-1")
    ctx = _ctx(tmp_path)

    def long_node(_node: Node, ctx: Context) -> Outcome:
        child = subprocess.Popen(("sleep", "60"), start_new_session=True)
        writers.note(ctx.slot, child.pid)
        Inbox(tmp_path).submit({"run": "r", "kind": "stop"}, _model(tmp_path))
        code = child.wait(timeout=20)
        writers.forget(ctx.slot, child.pid)
        return Outcome(ok=code == 0, output=f"exit {code}")

    executors = stoppable({"shell": long_node}, fake.record, poll_s=0.05)
    with pytest.raises(StoppedError):
        executors["shell"](_node("build"), ctx)
    fake.release()
    snap = _model(tmp_path).snapshot_tree()
    assert object_dict(object_rows(snap["intents"])[0])["state"] == "applied"
    assert object_dict(object_rows(snap["needRuns"])[0])["failedGate"] == "build · stopped by the owner"
    assert writers.alive(ctx.slot) == ()


WORKFLOW = """\
schema: factory.workflow/2
name: ask
version: 1
nodes:
  - id: plan
    kind: agent
    prompt: p.md
  - id: build
    kind: agent
    prompt: b.md
    depends_on: [plan]
"""


def _one_slot(repo: Path) -> Pool:
    env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    for args in (("init", "-q", "-b", "main"), ("commit", "-q", "--allow-empty", "-m", "first")):
        subprocess.run(("git", *args), cwd=repo, check=True, env=env)
    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    return pool


async def test_through_the_real_runner_a_question_ends_the_run_as_waiting_and_the_answer_resumes_it(tmp_path: Path) -> None:
    pool = _one_slot(tmp_path)
    plan = compile_plan(load(WORKFLOW))
    journal = SqliteJournal(tmp_path / ".yose" / "journal.sqlite")
    record = RunRecord(tmp_path, "r")
    calls: list[tuple[str, str]] = []

    def agent(node: Node, ctx: Context) -> Outcome:
        calls.append((node.id, ctx.feedback))
        if node.id == "build" and not ctx.feedback:
            return Outcome(ok=True, output="ASK-OWNER: Ship it behind a flag?\nOPTIONS: yes | no")
        return Outcome(ok=True, output=f"{node.id} done")

    async def go() -> RunResult:
        record.start(StartOptions(task="t", workflow="w.yaml", base="HEAD", budget_usd=None, steps=["plan", "build"]))
        result = await run_plan(
            plan,
            RunRequest(
                task="t",
                run_id="r",
                pool=pool,
                base="HEAD",
                journal=journal,
                guard=lambda: None,
                executors=asking({"prompt": agent}, record),
            ),
        )
        record.end(result.state, result.failed_node)
        return result

    first = await go()
    assert (first.state, first.failed_node) == ("waiting", "build")
    model = ReadModel(tmp_path, slots=pool_slots(tmp_path, every=0))
    model.refresh()
    snap = model.snapshot_tree()
    assert object_dict(object_rows(snap["slots"])[0])["state"] != "running", "nobody holds the lease while the owner thinks"
    assert (object_dict(object_rows(snap["cards"])[0])["lane"], object_dict(object_rows(snap["questions"])[0])["id"]) == ("hold", "build#1")
    assert snap["waitingRuns"] == [], "it waits for the owner, not for quota"

    Inbox(tmp_path).submit({"run": "r", "kind": "answer", "question": "build#1", "value": "yes"}, model)
    second = await go()
    assert second.state == "done"
    assert [node for node, _ in calls] == ["plan", "build", "build"], "plan came back from the journal: it did not run twice"
    assert calls[-1][1].endswith("The owner answered: yes")
    model.refresh()
    snap = model.snapshot_tree()
    assert (object_dict(object_rows(snap["cards"])[0])["lane"], object_dict(object_rows(snap["questions"])[0])["answer"]) == ("done", "yes")


def test_only_a_reply_that_ends_with_the_marker_is_a_question_and_nodes_do_not_take_each_others(tmp_path: Path) -> None:
    fake = FakeRun(tmp_path, "r")
    fake.start("t", "slot-1")
    replies = {
        "quote": "The prompt says `ASK-OWNER: <the question>`\nASK-OWNER: not this\nmore work\nAll done.",
        "crash": "ASK-OWNER: from a crash tail",
        "fix.2": "ASK-OWNER: Really?",
        "fix": "fixed",
    }
    executors = asking({"prompt": lambda node, _ctx: Outcome(ok=node.id != "crash", output=replies[node.id])}, fake.record)
    ctx = _ctx(tmp_path)

    def run(name: str) -> Outcome:
        return executors["prompt"](_node(name), ctx)

    assert run("quote").wait_until is None
    assert run("crash").wait_until is None, "a failed node fails; it does not become a question"
    assert run("fix.2").wait_until is not None
    assert (run("fix").ok, run("fix").wait_until) == (True, None), "the other node's open question is not this node's"
    assert _model(tmp_path).open_questions("r") == {"fix.2#1": []}


def test_a_stop_that_arrives_as_a_node_finishes_keeps_its_work_and_stops_before_the_next(tmp_path: Path) -> None:
    fake = FakeRun(tmp_path, "r")
    fake.start("t", "slot-1")
    ctx = _ctx(tmp_path)

    def node_that_starts_nothing(_node: Node, _ctx: Context) -> Outcome:
        Inbox(tmp_path).submit({"run": "r", "kind": "stop"}, _model(tmp_path))
        time.sleep(0.3)
        return Outcome(ok=True, output="finished")

    executors = stoppable({"shell": node_that_starts_nothing}, fake.record, poll_s=0.05)
    node = _node("build")
    assert executors["shell"](node, ctx).output == "finished", "journaled by the runner: not paid for twice"
    with pytest.raises(StoppedError):
        executors["shell"](node, ctx)


def test_an_asking_agent_may_give_background_and_what_each_option_leads_to(tmp_path: Path) -> None:
    fake = FakeRun(tmp_path, "r")
    fake.start("t", "slot-1")

    def agent(_node: Node, _ctx: Context) -> Outcome:
        reply = (
            "ASK-OWNER: Which profile?\nCONTEXT: The tests need the network.\n"
            "OPTIONS: strict => slower, safe | loose => fast, can reach the net"
        )
        return Outcome(ok=True, output=reply)

    asking({"prompt": agent}, fake.record)["prompt"](_node("plan"), _ctx(tmp_path))
    snap = _model(tmp_path).snapshot_tree()
    question = object_dict(object_rows(snap["questions"])[0])
    assert question["options"] == ["strict", "loose"]
    assert question["context"] == "The tests need the network."
    assert question["effects"] == {"strict": "slower, safe", "loose": "fast, can reach the net"}
    assert question["freeText"] is True


def test_a_missing_or_slow_codex_never_blocks_or_breaks_the_reader(tmp_path: Path) -> None:
    read = codex_meters({"HOME": str(tmp_path), "PATH": ""})
    began = time.monotonic()
    assert read() == [], "the first call answers at once with nothing"
    assert time.monotonic() - began < 1.0
    for _ in range(50):
        if not read():
            time.sleep(0.05)
    assert read() == [], "no sessions and no codex program: still nothing, still no error"
