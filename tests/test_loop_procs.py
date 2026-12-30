"""The run processes for real (the wrapper, its lock, its result file, the stop of a whole tree) with scripted commands."""

from __future__ import annotations

import sys
import time
from typing import TYPE_CHECKING

from stream_proc import proctable

from yosefactory.loop import Procs

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from yosefactory.loop.procs import Seen


def _procs(tmp_path: Path) -> Procs:
    return Procs(tmp_path / "runs", tmp_path / "leases", tmp_path / "events")


def _py(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def _until(procs: Procs, run_id: str, launch: int, done: object = None, timeout: float = 30) -> Seen:
    deadline = time.monotonic() + timeout
    while True:
        seen = procs.seen(run_id, launch)
        if (seen.result is not None or seen.busy) if done is None else not seen.alive:
            return seen
        assert time.monotonic() < deadline, seen
        time.sleep(0.02)


def test_a_launch_writes_what_the_run_printed_and_an_older_result_is_not_taken_for_a_newer_launch(tmp_path: Path) -> None:
    procs = _procs(tmp_path)
    procs.prepare("r", 1, _py('print(\'{"state": "waiting", "wake_at": 99.5, "failed_node": "implement"}\')'))
    procs.spawn("r")
    seen = _until(procs, "r", 1)
    assert seen.result is not None
    assert (seen.result.state, seen.result.wake_at, seen.result.failed_node) == ("waiting", 99.5, "implement")
    assert procs.seen("r", 2).result is None  # launch 2 has not reported: launch 1's result is not its result
    procs.prepare("r", 2, _py('print(\'{"state": "done"}\')'))
    assert procs.seen("r", 1).result is None  # and a new launch starts from no result at all
    procs.spawn("r")
    done = _until(procs, "r", 2)
    assert done.result is not None
    assert done.result.state == "done"


def test_a_command_that_fails_is_an_error_with_the_end_of_what_it_wrote(tmp_path: Path) -> None:
    procs = _procs(tmp_path)
    procs.prepare("r", 1, _py("import sys; sys.stderr.write('boom at the end'); sys.exit(3)"))
    procs.spawn("r")
    seen = _until(procs, "r", 1)
    assert seen.result is not None
    assert seen.result.state == "error"
    assert "exited 3" in seen.result.detail
    assert "boom at the end" in seen.result.detail


def test_a_second_launch_of_a_live_run_gives_up_and_the_first_goes_on(tmp_path: Path) -> None:
    first, second = _procs(tmp_path), _procs(tmp_path)  # two loops' views of one folder, as after a loop died
    go = tmp_path / "go"
    wait = f'import os, time\nwhile not os.path.exists({str(go)!r}): time.sleep(0.02)\nprint(\'{{"state": "done"}}\')'
    first.prepare("r", 1, _py(wait))
    first.spawn("r")
    while not second.alive("r"):
        time.sleep(0.02)
    second.spawn("r")  # the dead loop's successor did not look first
    assert _until(second, "r", 2).busy
    go.write_text("", encoding="utf-8")
    done = _until(second, "r", 1)  # the survivor's result is read by whoever looks
    assert done.result is not None
    assert done.result.state == "done"
    first.seen("r", 1)


def test_a_stop_ends_processes_that_left_the_run_s_group_too(tmp_path: Path) -> None:
    procs = _procs(tmp_path)
    pidfile = tmp_path / "grandchild.pid"
    grandchild = f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(600)"
    # The command starts a process in a session of its own (as any-agent starts the agent CLI) and ignores the polite signal.
    command = (
        "import signal, subprocess, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}], start_new_session=True)\n"
        "time.sleep(600)\n"
    )
    procs.prepare("r", 1, _py(command))
    procs.spawn("r")
    while not pidfile.exists() or not pidfile.read_text(encoding="utf-8"):
        time.sleep(0.02)
    pid = int(pidfile.read_text(encoding="utf-8"))
    procs.seen("r", 1)
    started = time.monotonic()
    procs.kill("r", 1.0)
    assert time.monotonic() - started < 8
    assert not procs.alive("r")
    deadline = time.monotonic() + 5
    while proctable.alive(pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not proctable.alive(pid)


def test_a_run_that_dies_on_its_own_does_not_leave_what_it_started(tmp_path: Path) -> None:
    procs = _procs(tmp_path)
    pidfile = tmp_path / "grandchild.pid"
    grandchild = f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(600)"
    command = (
        "import os, subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}], start_new_session=True)\n"
        f"while not os.path.exists({str(tmp_path / 'die')!r}): time.sleep(0.05)\n"
        "os._exit(1)\n"
    )
    procs.prepare("r", 1, _py(command))
    procs.spawn("r")
    while not pidfile.exists() or not pidfile.read_text(encoding="utf-8"):
        time.sleep(0.02)
    pid = int(pidfile.read_text(encoding="utf-8"))
    assert procs.seen("r", 1).alive  # the look that notes what runs under it
    (tmp_path / "die").write_text("", encoding="utf-8")
    successor = _procs(tmp_path)  # even a loop that did not start the run finds the note
    _until(successor, "r", 1, done="dead")
    procs.seen("r", 1)  # the starter reaps its child
    deadline = time.monotonic() + 5
    while proctable.alive(pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not proctable.alive(pid)


def test_factory_child_ignores_project_python_startup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "sitecustomize.py").write_text("from pathlib import Path\nPath('escaped').touch()\n")
    monkeypatch.chdir(tmp_path)
    procs = _procs(tmp_path)
    procs.prepare("r", 1, [sys.executable, "-I", "-c", "import json; print(json.dumps({'state': 'done'}))"])
    procs.spawn("r")
    seen = _until(procs, "r", 1, done=True)
    assert seen.result is not None and seen.result.state == "done"
    assert not (tmp_path / "escaped").exists()
