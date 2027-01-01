from __future__ import annotations

import json
import sys
import time
from typing import TYPE_CHECKING

from tests.feature.test_e2e import FEATURE as E2E_FEATURE
from tests.feature.test_e2e import Scene
from tests.feature.test_runner_builder import FEATURE, ITEM, _scene
from yosefactory.feature.driver import Driver
from yosefactory.feature.gitrun import git
from yosefactory.feature.record import Question, Record
from yosefactory.loop.procs import Procs, Result, Seen

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from yosefactory.feature.controller import World


def test_a_run_that_wrote_its_result_but_whose_process_has_not_exited_says_so(tmp_path: Path) -> None:
    procs = Procs(tmp_path / "runs", tmp_path / "leases", tmp_path / "events")
    procs.prepare("r1", 1, [sys.executable, "-c", "import time; time.sleep(60)"])
    procs.spawn("r1")
    try:
        deadline = time.monotonic() + 20
        while not procs.alive("r1") and time.monotonic() < deadline:
            time.sleep(0.05)
        (tmp_path / "runs" / "r1" / "result.json").write_text(json.dumps({"launch": 1, "state": "done"}), encoding="utf-8")
        seen = procs.seen("r1", 1)
    finally:
        procs.kill("r1", 0.2)
    assert seen.alive
    assert seen.result is not None
    assert "r1" not in seen.held_by
    assert "process" in seen.held_by


def test_a_finished_run_still_counted_alive_is_warned_about_with_the_reason(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, _pool, procs, builder, now = _scene(tmp_path)
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    procs.seen = lambda _run, _launch: Seen(alive=True, result=Result("done"), held_by="its child process 42 has not exited")  # type: ignore[method-assign]
    builder.start(ITEM, base, [])
    builder.runs(ITEM.key)
    assert capsys.readouterr().err == ""
    now[0] += 61
    [run] = builder.runs(ITEM.key)
    assert run.state == "running"
    err = capsys.readouterr().err
    assert f"{FEATURE}-T1-1" in err
    assert "still counts as alive" in err
    assert "its child process 42 has not exited" in err
    builder.runs(ITEM.key)
    assert capsys.readouterr().err == ""
    now[0] += 301
    builder.runs(ITEM.key)
    assert "still counts as alive" in capsys.readouterr().err


def test_a_slow_pass_is_reported_with_the_time_of_each_stage(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}})
    scene.start()
    now = [0.0]

    def world_for(_record: Record) -> World:
        now[0] += 45
        return scene.world()

    Driver(tmp_path / "records", scene.repo, world_for, clock=lambda: now[0]).pass_once()
    err = capsys.readouterr().err
    assert f"{E2E_FEATURE}: a pass took 45s" in err
    assert "observe " in err
    assert "tasks " in err


def test_a_driver_failed_question_closes_when_the_driver_works_again_and_reopens_on_a_new_failure(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}})
    scene.start()
    record = Record(tmp_path / "records", scene.repo.name, E2E_FEATURE)
    broken = [True]

    def world_for(_record: Record) -> World:
        if broken[0]:
            message = "the source is not set up"
            raise RuntimeError(message)
        return scene.world()

    now = [0.0]
    driver = Driver(tmp_path / "records", scene.repo, world_for, clock=lambda: now[0])
    driver.pass_once()
    assert record.is_open("driver-failed")
    broken[0] = False
    now[0] += 100
    driver.pass_once()
    assert not record.is_open("driver-failed")
    assert [q.answer for q in record.questions() if q.id == "driver-failed"] == ["the driver works again"]
    broken[0] = True
    now[0] += 100
    driver.pass_once()
    assert record.is_open("driver-failed")


def test_a_driver_failed_question_from_an_earlier_process_closes_on_the_first_good_pass(tmp_path: Path) -> None:
    scene = Scene(tmp_path, {"T1": {"badge.txt": "b\n"}})
    scene.start()
    record = Record(tmp_path / "records", scene.repo.name, E2E_FEATURE)
    record.put(Question("driver-failed", "failed 1 time(s)", (), "cheap"))
    Driver(tmp_path / "records", scene.repo, lambda _record: scene.world()).pass_once()
    assert not record.is_open("driver-failed")
