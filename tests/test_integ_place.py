from __future__ import annotations

import asyncio
import contextlib
import gc
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import any_workflow
import pytest
from any_pipeline import MemoryJournal
from any_workflow import Node, Plan
from sqlite_journal import SqliteJournal

from yosefactory import proc
from yosefactory.case import CaptureOptions, Case, CasePool, RestoreOptions, capture, next_number, restore, run_id
from yosefactory.runner import Context, Executor, Outcome, RunRequest, run_plan
from yosefactory.slots import NoFreeSlotError, Pool

_ENVIRONMENT_KEYS = ("PATH", "HOME")
_PREPARED_SLOT_NAMES = ("slot-1", "slot-2")

ENV = {
    **{k: v for k, v in os.environ.items() if k in _ENVIRONMENT_KEYS},
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@x",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@x",
}
TWO_NODES = """\
schema: factory.workflow/2
name: integ
version: 1
nodes:
  - id: change
    kind: tool
    exec: shell
    argv: [unused]
  - id: finish
    kind: tool
    exec: shell
    depends_on: [change]
    argv: [unused]
"""
OK = (0, "")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(("git", *args), cwd=cwd, check=True, capture_output=True, text=True, env=ENV).stdout.strip()


def _plan() -> Plan:
    return any_workflow.compile_plan(any_workflow.load(TWO_NODES))


def _nothing() -> None:
    return None


def _ok(_node: Node, _ctx: Context) -> Outcome:
    return Outcome(ok=True, output="ok")


def _running(pid: int) -> bool:

    stat = subprocess.run(("ps", "-o", "stat=", "-p", str(pid)), check=False, capture_output=True, text=True).stdout.strip()
    return bool(stat) and not stat.startswith("Z")


def _popens() -> list[subprocess.Popen[bytes]]:

    return [thing for thing in gc.get_objects() if isinstance(thing, subprocess.Popen)]


def _stop(pid: int) -> None:

    with contextlib.suppress(ProcessLookupError, PermissionError):
        if os.getpgid(pid) == pid != os.getpgid(0):
            os.killpg(pid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("one", encoding="utf-8")
    (path / "justfile").write_text("bootstrap:\n  true\n", encoding="utf-8")
    (path / "uv.lock").write_text("v1", encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-qm", "first")
    return path


async def test_a_waiting_run_still_has_its_slot_when_it_wakes(repo: Path, tmp_path: Path) -> None:

    pool = Pool(repo, ENV)
    pool.ensure(2, "HEAD")
    journal = SqliteJournal(tmp_path / "j.sqlite")

    def no_quota_at_finish(node: Node, _ctx: Context) -> Outcome:
        return Outcome(ok=True, output="ok") if node.id == "change" else Outcome(ok=False, output="", wait_until=time.time() + 60)

    async def run(run: str, executor: Executor) -> str:
        result = await run_plan(
            _plan(),
            RunRequest(task="t", run_id=run, pool=pool, base="main", journal=journal, guard=_nothing, executors={"shell": executor}),
        )
        return result.state

    assert await run("run-a", no_quota_at_finish) == "waiting"
    assert await run("run-b", _ok) == "done"
    assert await run("run-a", _ok) == "done"


def test_the_next_lease_after_a_park_is_clean(repo: Path) -> None:

    pool = Pool(repo, ENV)
    pool.ensure(2, "HEAD")
    first = pool.acquire("main", label="run-1")
    nested = first.path / "vendor"
    nested.mkdir()
    _git(nested, "init", "-q")
    (nested / "work.txt").write_text("precious", encoding="utf-8")
    _git(nested, "add", ".")
    _git(nested, "commit", "-qm", "inner")
    assert pool.park(first, "run-1", "failed") == "yose/parked/run-1"
    first.release()
    with pool.acquire("main", label="run-2") as second:
        assert _git(second.path, "status", "--porcelain") == ""


def test_a_parked_nested_repository_keeps_its_files(repo: Path) -> None:

    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    with pool.acquire("main", label="run-1") as lease:
        nested = lease.path / "vendor"
        nested.mkdir()
        _git(nested, "init", "-q")
        (nested / "work.txt").write_text("precious", encoding="utf-8")
        _git(nested, "add", ".")
        _git(nested, "commit", "-qm", "inner")
        branch = pool.park(lease, "run-1", "failed")
    listed = _git(repo, "ls-tree", "-r", "--name-only", branch or "HEAD")
    assert "vendor/work.txt" in listed.splitlines()


def test_a_slot_git_cannot_move_does_not_stop_the_lease_of_another_free_slot(repo: Path) -> None:

    pool = Pool(repo, ENV)
    pool.ensure(2, "HEAD")
    slot_1 = repo / ".yose" / "slots" / "slot-1"
    lock = _git(slot_1, "rev-parse", "--absolute-git-dir") + "/index.lock"
    with Path(lock).open("w", encoding="utf-8"):
        pass
    assert [s.state for s in pool.status()] == ["free", "free"]
    with pool.acquire("main", label="run-1") as lease:
        assert lease.name in _PREPARED_SLOT_NAMES


async def test_a_writers_row_from_before_a_restart_does_not_get_another_group_killed(repo: Path, tmp_path: Path) -> None:

    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    journal = SqliteJournal(tmp_path / "j.sqlite")

    def dies_at_finish(node: Node, _ctx: Context) -> Outcome:
        if node.id == "finish":
            message = "the machine went down"
            raise RuntimeError(message)
        return Outcome(ok=True, output="ok")

    async def run(executor: Executor) -> str:
        result = await run_plan(
            _plan(),
            RunRequest(task="t", run_id="run-1", pool=pool, base="main", journal=journal, guard=_nothing, executors={"shell": executor}),
        )
        return result.state

    with pytest.raises(RuntimeError):
        await run(dies_at_finish)
    out, group = await asyncio.to_thread(_start_bystander)
    bystander = int(out.strip())
    try:
        assert os.getpgid(bystander) == group
        writers_file = repo / ".yose" / "slots" / "slot-1.writers"
        writers_file.write_text(f"{group} Mon Jan  1 00:00:00 2024\n", encoding="utf-8")
        assert await run(_ok) == "done"
        assert _running(bystander)
    finally:
        _stop(bystander)


def test_a_node_runs_where_ps_is_not_installed(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    slot = tmp_path / "slot-1"
    slot.mkdir()
    pid_file = tmp_path / "pid"
    empty = tmp_path / "bin"
    empty.mkdir()
    before = _popens()
    monkeypatch.setenv("PATH", str(empty))
    argv = (
        sys.executable,
        "-c",
        f"import os, time; from pathlib import Path; Path({str(pid_file)!r}).write_text(str(os.getpid())); time.sleep(2)",
    )
    try:
        code, _ = proc.run(argv, slot, env={"PATH": ENV["PATH"]}, slot=slot)
    except FileNotFoundError as exc:
        monkeypatch.undo()
        deadline = time.monotonic() + 2
        while not (pid_file.exists() and pid_file.read_text(encoding="utf-8").strip()) and time.monotonic() < deadline:
            time.sleep(0.05)
        child = int(pid_file.read_text(encoding="utf-8"))
        left = _running(child)
        _stop(child)
        pytest.fail(f"proc.run raised {exc!r}; its child was left running: {left}")
    finally:
        monkeypatch.undo()
        for mine in _popens():
            if any(mine is known for known in before):
                continue
            if mine.poll() is None:
                _stop(mine.pid)
            mine.wait()
            if mine.stdout is not None:
                mine.stdout.close()
    assert code == 0


def _dead_then_next_trial(repo: Path, root: Path, journal: MemoryJournal) -> tuple[Case, str, str]:

    case = capture(repo, "main", "fix the bug", CaptureOptions(root=root))
    made: list[str] = []

    def commits_then_dies(node: Node, ctx: Context) -> Outcome:
        if node.id == "finish":
            message = "the runner died"
            raise RuntimeError(message)
        (ctx.slot / "t1.txt").write_text("work of trial 1", encoding="utf-8")
        _git(ctx.slot, "add", "t1.txt")
        _git(ctx.slot, "commit", "-qm", "trial 1")
        made.append(_git(ctx.slot, "rev-parse", "HEAD"))
        return Outcome(ok=True, output="ok")

    def trial(number: int, executor: Executor) -> None:
        pool = CasePool(repo, case, root=root, number=number, run=lambda *_: OK)
        asyncio.run(
            run_plan(
                _plan(),
                RunRequest(
                    task=case.task,
                    run_id=run_id(case, number),
                    pool=pool,
                    base=case.base,
                    journal=journal,
                    guard=_nothing,
                    executors={"shell": executor},
                ),
            )
        )

    first = next_number(root, case)
    with pytest.raises(RuntimeError):
        trial(first, commits_then_dies)
    trial(next_number(root, case), _ok)
    return case, run_id(case, first), made[0]


def test_a_dead_trials_commit_survives_the_next_trial_of_its_case(repo: Path, tmp_path: Path) -> None:

    root = tmp_path / "cases"
    case, _, commit = _dead_then_next_trial(repo, root, MemoryJournal())
    slot = next((root / case.id / "kept").glob("*/slot-1"))
    found = subprocess.run(("git", "cat-file", "-e", f"{commit}^{{commit}}"), cwd=slot, check=False, capture_output=True, env=ENV)
    assert found.returncode == 0


def test_a_resumed_trial_does_not_continue_in_another_trials_checkout(repo: Path, tmp_path: Path) -> None:

    root = tmp_path / "cases"
    journal = MemoryJournal()
    case, first_run, _ = _dead_then_next_trial(repo, root, journal)
    seen: list[bool] = []

    def looks(_node: Node, ctx: Context) -> Outcome:
        seen.append((ctx.slot / "t1.txt").exists())
        return Outcome(ok=True, output="ok")

    pool = CasePool(repo, case, root=root, number=1, run=lambda *_: OK)
    try:
        asyncio.run(
            run_plan(
                _plan(),
                RunRequest(
                    task=case.task, run_id=first_run, pool=pool, base=case.base, journal=journal, guard=_nothing, executors={"shell": looks}
                ),
            )
        )
    except NoFreeSlotError:
        return
    assert seen == [True]


def test_a_trial_number_is_never_given_twice(repo: Path, tmp_path: Path) -> None:

    root = tmp_path / "cases"
    case = capture(repo, "main", "fix the bug", CaptureOptions(root=root))
    lease, trial = restore(repo, case, RestoreOptions(label="t", root=root, run=lambda *_: OK, number=2))
    lease.release()
    assert trial.number == 2
    assert next_number(root, case) != 2


def _start_bystander() -> tuple[str, int]:
    with subprocess.Popen(
        ("/bin/sh", "-c", "sleep 60 >/dev/null 2>&1 & echo $!"), stdout=subprocess.PIPE, text=True, start_new_session=True
    ) as launcher:
        out, _ = launcher.communicate()
    return out, launcher.pid
