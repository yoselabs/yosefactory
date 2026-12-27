"""The runner's side: the run record, stop between nodes, a retry confirmed by the run that starts, and the real slot pool."""

from __future__ import annotations

import json
import os
import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from yosefactory.runner import Context, Outcome
from yosefactory.serve import __main__ as cli
from yosefactory.serve.adapters import file_tracker, pool_slots, relaunch
from yosefactory.serve.fake import FakeRun, lease_slots
from yosefactory.serve.hooks import RunRecord, StoppedError, stoppable
from yosefactory.serve.intents import Inbox, Intent
from yosefactory.serve.model import ReadModel
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from pathlib import Path

    from any_workflow import Node

ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}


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
    node = cast("Node", SimpleNamespace(id="build"))
    executors["shell"](node, ctx)
    inbox.submit({"run": "r", "kind": "stop"}, _model(tmp_path))
    with pytest.raises(StoppedError):
        executors["shell"](node, ctx)
    fake.release()
    assert ran == ["build"]
    assert inbox.pending("r") == []
    model = _model(tmp_path)
    snap = model.snapshot()
    assert snap["intents"][0]["state"] == "applied"  # type: ignore[index]
    assert snap["needRuns"][0]["failedGate"] == "build · stopped by the owner"  # type: ignore[index]

    inbox.submit({"run": "r", "kind": "retry"}, model)
    RunRecord(tmp_path, "r").start(task="t", workflow="w.yaml", base="origin/main", budget_usd=None)
    assert [i["state"] for i in _model(tmp_path).snapshot()["intents"]] == ["applied", "applied"]  # type: ignore[union-attr]


def test_a_stop_that_arrives_after_the_run_ended_is_rejected_by_the_next_start(tmp_path: Path) -> None:
    fake = FakeRun(tmp_path, "r")
    fake.start("t", "slot-1")
    Inbox(tmp_path).submit({"run": "r", "kind": "stop"}, _model(tmp_path))
    fake.release()  # the runner died before it saw the stop
    fake.record.start(task="t", workflow="w.yaml", base="origin/main", budget_usd=1.0)
    intent = _model(tmp_path).snapshot()["intents"][0]  # type: ignore[index]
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
        floor = model.snapshot()["slots"]
        assert [s["state"] for s in floor] == ["running", "free", "look"]  # type: ignore[union-attr]
        assert floor[2]["problems"] == 1  # type: ignore[index]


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
    assert [a[3:] for a in started] == [[*expected, "--base=origin/main", "--budget-usd=1.5"]]


def test_the_command_line_serves_until_interrupted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def interrupted(_self: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("yosefactory.serve.web.Server.serve_forever", interrupted)
    assert cli.main([str(tmp_path), "--port", "0", "--allow-launch"]) == 0
    assert "http://127.0.0.1:" in capsys.readouterr().err


def test_a_stop_that_arrives_during_the_last_node_is_rejected_when_the_run_ends(tmp_path: Path) -> None:
    fake = FakeRun(tmp_path, "r")
    fake.start("t", "slot-1")
    Inbox(tmp_path).submit({"run": "r", "kind": "stop"}, _model(tmp_path))
    fake.finish("done")
    intent = _model(tmp_path).snapshot()["intents"][0]  # type: ignore[index]
    assert (intent["state"], intent["note"]) == ("rejected", "the run ended first")
