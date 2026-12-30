"""Adversarial review of slots, writers, park and the case pool on the combined branch: each test states what SHOULD hold.

Every test here fails on the code as merged. No test signals a process group it did not start itself.
"""

from __future__ import annotations

import contextlib
import gc
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

import any_workflow
import pytest
from any_pipeline import MemoryJournal
from sqlite_journal import SqliteJournal

from yosefactory import proc
from yosefactory.case import Case, CasePool, capture, next_number, restore, run_id
from yosefactory.runner import Context, Outcome, run_plan
from yosefactory.slots import NoFreeSlotError, Pool

if TYPE_CHECKING:
    from any_workflow import Node, Plan

    from yosefactory.runner import Executor

ENV = {
    **{k: v for k, v in os.environ.items() if k in ("PATH", "HOME")},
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
    """Whether ``pid`` is a process that still runs (a zombie nobody reaped does not count)."""
    stat = subprocess.run(("ps", "-o", "stat=", "-p", str(pid)), check=False, capture_output=True, text=True).stdout.strip()
    return bool(stat) and not stat.startswith("Z")


def _popens() -> list[subprocess.Popen[bytes]]:
    """Every Popen object alive in this process (a test compares before and after to find the ones its own call made)."""
    return [thing for thing in gc.get_objects() if isinstance(thing, subprocess.Popen)]


def _stop(pid: int) -> None:
    """Kill ``pid``, and its group when it leads one of its own: never the group the tests themselves run in."""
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


# --- 1. a run that waits for quota loses its slot to the next run, and can then never be resumed ---


async def test_a_waiting_run_still_has_its_slot_when_it_wakes(repo: Path, tmp_path: Path) -> None:
    """A run in state ``waiting`` (no license had quota) is told to come back at ``wake_at``: another run started meanwhile
    must take another slot, so the waiting run can go on. Today its clean slot reads free, the next run takes it (the first
    free one, even with a second slot idle), and the waiting run raises SlotReusedError for ever after."""
    pool = Pool(repo, ENV)
    pool.ensure(2, "HEAD")
    journal = SqliteJournal(tmp_path / "j.sqlite")

    def no_quota_at_finish(node: Node, _ctx: Context) -> Outcome:
        return Outcome(ok=True, output="ok") if node.id == "change" else Outcome(ok=False, output="", wait_until=time.time() + 60)

    async def run(run: str, executor: Executor) -> str:
        result = await run_plan(
            _plan(), task="t", run_id=run, pool=pool, base="main", journal=journal, guard=_nothing, executors={"shell": executor}
        )
        return result.state

    assert await run("run-a", no_quota_at_finish) == "waiting"
    assert await run("run-b", _ok) == "done"  # a second slot is idle the whole time
    assert await run("run-a", _ok) == "done"  # today: SlotReusedError, run-a is lost with whatever its first node committed


# --- 2. park: a nested repository is parked as a bare link, and its folder is handed to the next run as leftovers ---


def test_the_next_lease_after_a_park_is_clean(repo: Path) -> None:
    """A run that left a folder with its own ``.git`` (a clone, a test fixture, ``git init`` by an agent) is parked, and the
    next run then gets a clean slot. Today ``git add -A`` records the folder as a gitlink, the slot reads clean, and the
    detach at the next lease leaves the folder behind: the next run starts in a dirty slot (the shipped ``seal`` step dies on
    that), fails, is parked the same way, and so does every run after it, because the first free slot is always this one."""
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
        assert _git(second.path, "status", "--porcelain") == ""  # today: "?? vendor/" in the slot run-2 was just given


def test_a_parked_nested_repository_keeps_its_files(repo: Path) -> None:
    """``park`` promises that nothing is thrown away and all of it is in the commit. A nested repository's files are not:
    the parked commit holds only a link to a commit that exists nowhere but in the slot's folder."""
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
    assert "vendor/work.txt" in listed.splitlines()  # today: one entry "vendor" of mode 160000


# --- 3. one slot git cannot check out stops every lease, also while other slots are free ---


def test_a_slot_git_cannot_move_does_not_stop_the_lease_of_another_free_slot(repo: Path) -> None:
    """A node killed at its time limit (SIGKILL to its group, by design) while git wrote the index leaves ``index.lock``.
    The slot still reads free and clean, so every later ``acquire`` tries it first and raises git's error; slot-2 is free
    and is never tried. The pool should skip (or repair) the slot it cannot move and lease the next one."""
    pool = Pool(repo, ENV)
    pool.ensure(2, "HEAD")
    slot_1 = repo / ".yose" / "slots" / "slot-1"
    lock = _git(slot_1, "rev-parse", "--absolute-git-dir") + "/index.lock"
    with Path(lock).open("w", encoding="utf-8"):
        pass
    assert [s.state for s in pool.status()] == ["free", "free"]
    with pool.acquire("main", label="run-1") as lease:  # today: git_porcelain's error, for every run, until a person removes the lock
        assert lease.name in ("slot-1", "slot-2")


# --- 4. writers: a row left from before a restart gets an unrelated process group killed ---


async def test_a_writers_row_from_before_a_restart_does_not_get_another_group_killed(repo: Path, tmp_path: Path) -> None:
    """The runner dies with the machine (or its container), so the ``.writers`` row of its node stays. After the restart the
    same number is the id of a process group that has nothing to do with the factory and whose first process has ended (any
    ``launcher & exit``). ``alive`` reads "the leader is gone but members remain" as the noted group, so resuming the run
    sends that group SIGKILL, and until then ``status`` shows the slot as leased. A row must only match the group it noted.

    The group here is started by this test: a shell that leaves ``sleep`` behind in its own new session and ends."""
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
            _plan(), task="t", run_id="run-1", pool=pool, base="main", journal=journal, guard=_nothing, executors={"shell": executor}
        )
        return result.state

    with pytest.raises(RuntimeError):
        await run(dies_at_finish)
    with subprocess.Popen(  # noqa: ASYNC220
        ("/bin/sh", "-c", "sleep 60 >/dev/null 2>&1 & echo $!"), stdout=subprocess.PIPE, text=True, start_new_session=True
    ) as launcher:
        out, _ = launcher.communicate()
    bystander = int(out.strip())
    try:
        assert os.getpgid(bystander) == launcher.pid  # the group lives on, its leader has ended
        writers_file = repo / ".yose" / "slots" / "slot-1.writers"
        writers_file.write_text(f"{launcher.pid} Mon Jan  1 00:00:00 2024\n", encoding="utf-8")  # noted before the restart
        assert await run(_ok) == "done"
        assert _running(bystander)  # today: killed by Pool.reacquire -> writers.stop
    finally:
        _stop(bystander)


# --- 5. writers: without `ps` every node raises out of the run and leaves its child running ---


def test_a_node_runs_where_ps_is_not_installed(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Slim container images ship no ``ps`` (procps). ``proc.run`` documents that a command that cannot be started is exit 127,
    never an exception; noting the writer must not be the thing that raises. Today ``writers.note`` raises FileNotFoundError
    after the child was started, outside the ``try`` that would stop it: the run crashes and the child goes on in the slot."""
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
        _stop(child)  # the group this test's own proc.run call started
        pytest.fail(f"proc.run raised {exc!r}; its child was left running: {left}")
    finally:
        monkeypatch.undo()
        for mine in _popens():  # whatever proc.run started and did not reap: stop it, wait for it, close its pipe
            if any(mine is known for known in before):
                continue
            if mine.poll() is None:
                _stop(mine.pid)
            mine.wait()
            if mine.stdout is not None:
                mine.stdout.close()
    assert code == 0


# --- 6. the case pool: a new trial destroys a dead trial's work, and the dead trial then resumes in the new trial's checkout ---


def _dead_then_next_trial(repo: Path, root: Path, journal: MemoryJournal) -> tuple[Case, str, str]:
    """Trial 1 commits in its checkout and its runner dies; trial 2 of the same case then runs to its end."""
    import asyncio  # noqa: PLC0415

    case = capture(repo, "main", "fix the bug", root=root)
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
                task=case.task,
                run_id=run_id(case, number),
                pool=pool,
                base=case.base,
                journal=journal,
                guard=_nothing,
                executors={"shell": executor},
            )
        )

    first = next_number(root, case)
    with pytest.raises(RuntimeError):
        trial(first, commits_then_dies)
    trial(next_number(root, case), _ok)
    return case, run_id(case, first), made[0]


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_dead_trials_commit_survives_the_next_trial_of_its_case(repo: Path, tmp_path: Path) -> None:
    """The shared pool no longer resets a slot over a dead run's commits; the case pool still does: the next trial takes
    the same checkout, hard-resets it, deletes every ref and prunes, so the dead trial's commit is gone from the disk."""
    root = tmp_path / "cases"
    case, _, commit = _dead_then_next_trial(repo, root, MemoryJournal())
    slot = root / case.id / "slots" / "slot-1"
    found = subprocess.run(("git", "cat-file", "-e", f"{commit}^{{commit}}"), cwd=slot, check=False, capture_output=True, env=ENV)
    assert found.returncode == 0  # today: pruned; three more checkouts were free and unused


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_resumed_trial_does_not_continue_in_another_trials_checkout(repo: Path, tmp_path: Path) -> None:
    """Resuming the dead trial must give it its own work or refuse (as ``Pool.reacquire`` does with SlotReusedError).
    ``CasePool.reacquire`` checks nothing: the journal says ``change`` is done, so ``finish`` runs in a checkout that holds
    trial 2's state and none of trial 1's, and the trial is reported done."""
    import asyncio  # noqa: PLC0415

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
                task=case.task,
                run_id=first_run,
                pool=pool,
                base=case.base,
                journal=journal,
                guard=_nothing,
                executors={"shell": looks},
            )
        )
    except NoFreeSlotError:
        return  # refused: correct
    assert seen == [True]  # today: [False], finish ran on a tree without the work its journal says was done


@pytest.mark.xfail(strict=True, reason="open finding on the combined branch, see the assessment")
def test_a_trial_number_is_never_given_twice(repo: Path, tmp_path: Path) -> None:
    """``next_number`` counts the record files, so one gap (a trial started with an explicit ``--trial``, a record removed)
    makes it hand out a number that exists: the new trial overwrites that record and takes that trial's run id, so the
    journal answers with the other trial's nodes and nothing runs."""
    root = tmp_path / "cases"
    case = capture(repo, "main", "fix the bug", root=root)
    lease, trial = restore(repo, case, label="t", root=root, run=lambda *_: OK, number=2)
    lease.release()
    assert trial.number == 2
    assert next_number(root, case) != 2  # today: 2 again, run id case-<id>-t002 for a second, different trial
