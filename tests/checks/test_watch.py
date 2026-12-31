from __future__ import annotations

import json
import os
import threading
import time
from typing import TYPE_CHECKING

from gate_runner.runlog import open_run

from yosefactory.checks.watch import GateWatch
from yosefactory.events import EventLog
from yosefactory.executors import one_check_at_a_time

if TYPE_CHECKING:
    from pathlib import Path

    import pytest
    from gate_runner.runlog import RunLog


def _at(value: object, *path: str | int) -> object:
    for key in path:
        if isinstance(value, dict) and isinstance(key, str):
            value = value.get(key)
        elif isinstance(value, list) and isinstance(key, int):
            value = value[key]
        else:
            return None
    return value


def _lines(path: Path) -> list[object]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _gate(tmp_path: Path) -> tuple[RunLog, Path]:
    run = open_run(tmp_path, {"GATE_LOG_ROOT": str(tmp_path / "logs"), "PATH": os.environ["PATH"]}, argv=["gate"], runner="just")
    assert run is not None
    return run, run.root


def test_a_gate_in_progress_is_written_when_it_changes_and_not_when_it_does_not(tmp_path: Path) -> None:
    run, folder = _gate(tmp_path)
    events = tmp_path / "events.jsonl"
    clock = iter(range(1000, 2000, 5))
    watch = GateWatch(EventLog(events), "gate", 1, folder, clock=lambda: float(next(clock)) + time.time() - 1000)
    run.plan(["lint", "test"], {}, {})
    run.mark("lint", "running")
    run.launched("lint")
    watch.poll()
    watch.poll()
    first = _lines(events)
    assert len(first) == 1
    assert (_at(first[0], "type"), _at(first[0], "node"), _at(first[0], "done")) == ("gate", "gate", False)
    assert [(_at(first[0], "steps", i, "step"), _at(first[0], "steps", i, "state")) for i in (0, 1)] == [
        ("lint", "running"),
        ("test", "pending"),
    ]
    run.mark("lint", "pass", 2)
    watch.poll()
    assert len(_lines(events)) == 2


def test_the_final_event_carries_the_end_of_a_failed_steps_log_with_secrets_masked(tmp_path: Path) -> None:
    run, folder = _gate(tmp_path)
    events = tmp_path / "events.jsonl"
    watch = GateWatch(EventLog(events), "gate", 2, folder)
    run.plan(["lint"], {}, {})
    run.mark("lint", "running")
    run.launched("lint")
    run.log("lint").write_text("error: bad\ntoken: ghp_" + "A" * 36 + "\n", encoding="utf-8")
    run.mark("lint", "FAIL", 1)
    watch.poll(final=True)
    last = _lines(events)[-1]
    tail = str(_at(last, "steps", 0, "tail"))
    assert (_at(last, "done"), _at(last, "steps", 0, "state")) == (True, "fail")
    assert "error: bad" in tail
    assert "ghp_" not in tail


def test_a_summary_left_by_an_earlier_gate_is_not_shown_as_this_one(tmp_path: Path) -> None:
    run, folder = _gate(tmp_path)
    run.plan(["lint"], {}, {})
    events = tmp_path / "events.jsonl"
    watch = GateWatch(EventLog(events), "gate", 1, folder, clock=lambda: time.time() + 3600)
    watch.poll(final=True)
    assert _lines(events) == []


def test_a_check_waiting_for_the_check_lock_says_who_holds_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YOSE_CHECK_LOCK", str(tmp_path / "check.lock"))
    seen: list[dict[str, object]] = []
    inside, release = threading.Event(), threading.Event()

    def holder() -> None:
        with one_check_at_a_time("run 7gq"):
            inside.set()
            release.wait(5)

    thread = threading.Thread(target=holder)
    thread.start()
    assert inside.wait(5)

    def second() -> None:
        with one_check_at_a_time("run abc", seen.append):
            pass

    waiter = threading.Thread(target=second)
    waiter.start()
    deadline = time.time() + 5
    while not seen and time.time() < deadline:
        time.sleep(0.05)
    release.set()
    thread.join(5)
    waiter.join(5)
    assert seen[0]["for"] == "check lock"
    assert _at(seen[0], "holder", "who") == "run 7gq"
