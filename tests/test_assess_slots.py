from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING

import any_workflow
import pytest
from any_pipeline import Entry, fingerprint
from sqlite_journal import SqliteJournal

from yosefactory import app as app_module
from yosefactory import writers
from yosefactory.bootstrap import wanted_slots
from yosefactory.runner import BASE_NODE, Context, Outcome, RunRequest, run_plan
from yosefactory.slots import NoFreeSlotError, Pool

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from any_workflow import Node, Plan

_ENVIRONMENT_KEYS = ("PATH", "HOME")

ENV = {
    **{k: v for k, v in os.environ.items() if k in _ENVIRONMENT_KEYS},
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@x",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@x",
}
TWO_NODES = """\
schema: factory.workflow/2
name: assess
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


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(("git", *args), cwd=cwd, check=True, capture_output=True, text=True, env=ENV).stdout.strip()


def _plan(text: str = TWO_NODES) -> Plan:
    return any_workflow.compile_plan(any_workflow.load(text))


def _nothing() -> None:
    return None


def _one_slot(_root: Path) -> int:
    return 1


def _commit_on_run_branch(slot: Path, run: str, name: str) -> str:

    _git(slot, "checkout", "-q", "-B", f"yose/{run}")
    (slot / name).write_text(f"work of {run}", encoding="utf-8")
    _git(slot, "add", name)
    _git(slot, "commit", "-qm", f"work of {run}")
    return _git(slot, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("one", encoding="utf-8")
    _git(path, "add", "a.txt")
    _git(path, "commit", "-qm", "first")
    return path


@pytest.fixture
def clone(tmp_path: Path) -> Path:

    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "first")
    _git(tmp_path, "clone", "-q", str(origin), "repo")
    return tmp_path / "repo"


def _yose(repo: Path, workflow: Path, run_id: str) -> subprocess.Popen[str]:
    argv = (sys.executable, "-m", "yosefactory", "run", "--workflow", str(workflow), "--repo", str(repo), "--task", "t", "--run-id", run_id)
    return subprocess.Popen(argv, env=ENV, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)


def _reap(proc: subprocess.Popen[str]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()
    for pipe in (proc.stdout, proc.stderr):
        if pipe:
            pipe.close()


def test_a_dead_runs_unpushed_commit_survives_the_next_lease_of_its_slot(repo: Path) -> None:

    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    first = pool.acquire("main", label="run-1")
    work = _commit_on_run_branch(first.path, "run-1", "work.txt")
    first.release()
    pool.acquire("main", label="run-2")
    assert _git(repo, "rev-parse", "yose/run-1") == work


def test_a_fresh_lease_is_not_left_on_the_previous_runs_branch(repo: Path) -> None:

    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    first = pool.acquire("main", label="run-1")
    _commit_on_run_branch(first.path, "run-1", "work.txt")
    first.release()
    second = pool.acquire("main", label="run-2")
    assert _git(second.path, "rev-parse", "--abbrev-ref", "HEAD") != "yose/run-1"


async def test_a_resume_does_not_continue_in_a_slot_another_run_has_reset(repo: Path, tmp_path: Path) -> None:

    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    journal = SqliteJournal(tmp_path / "j.sqlite")
    plan = _plan()
    seen: list[bool] = []

    def make(*, die: bool) -> Callable[[Node, Context], Outcome]:
        def fake(node: Node, ctx: Context) -> Outcome:
            if node.id == "change":
                _commit_on_run_branch(ctx.slot, ctx.run, f"{ctx.run}.txt")
                return Outcome(ok=True, output="changed")
            if die:
                message = "killed"
                raise RuntimeError(message)
            seen.append((ctx.slot / f"{ctx.run}.txt").exists())
            return Outcome(ok=True, output="finished")

        return fake

    async def run(run_id: str, *, die: bool) -> None:
        await run_plan(
            plan,
            RunRequest(
                task="t", run_id=run_id, pool=pool, base="main", journal=journal, guard=_nothing, executors={"shell": make(die=die)}
            ),
        )

    with pytest.raises(RuntimeError, match="killed"):
        await run("run-a", die=True)
    await run("run-b", die=False)
    seen.clear()
    refused = False
    try:
        await run("run-a", die=False)
    except NoFreeSlotError:
        refused = True
    assert refused or seen == [True]


ORPHAN = """\
schema: factory.workflow/2
name: orphan
version: 1
nodes:
  - id: slow
    kind: tool
    exec: shell
    argv: [bash, -c, "mkdir -p .yose; touch .yose/started; sleep 30; echo late > late.txt"]
"""


def _start_slow_run(clone: Path, tmp_path: Path) -> tuple[subprocess.Popen[str], Path]:
    workflow = tmp_path / "w.yaml"
    workflow.write_text(ORPHAN, encoding="utf-8")
    first = _yose(clone, workflow, "run-1")
    slot = clone / ".yose" / "slots" / "slot-1"
    started = slot / ".yose" / "started"
    for _ in range(300):
        if started.exists():
            break
        time.sleep(0.1)
    assert started.exists()
    return first, slot


def _kill_groups(groups: tuple[int, ...]) -> None:
    for pgid in groups:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pgid, signal.SIGKILL)


def test_a_slot_is_not_leased_again_while_a_dead_runs_child_is_still_alive_in_it(clone: Path, tmp_path: Path) -> None:

    first, slot = _start_slow_run(clone, tmp_path)
    orphans: tuple[int, ...] = ()
    orphan: subprocess.Popen[bytes] | None = None
    try:
        os.kill(first.pid, signal.SIGKILL)
        first.wait()
        for _ in range(50):
            if not writers.alive(slot):
                break
            time.sleep(0.1)
        assert writers.alive(slot) == ()

        orphan = subprocess.Popen(("sleep", "30"), cwd=slot, start_new_session=True)
        writers.note(slot, orphan.pid)
        orphans = writers.alive(slot)
        assert orphans, "the noted child should be running for this test to mean anything"
        pool = Pool(clone, ENV)
        assert pool.status()[0].state == "leased"
        with pytest.raises(NoFreeSlotError):
            pool.acquire("origin/main", label="run-2")
        pool.reacquire("slot-1", label="run-1").release()
        assert writers.alive(slot) == ()
        assert pool.status()[0].state == "free"
    finally:
        _kill_groups(orphans)
        if orphan is not None:
            orphan.wait()
        _reap(first)


def test_a_runner_told_to_stop_takes_its_nodes_child_with_it(clone: Path, tmp_path: Path) -> None:

    first, slot = _start_slow_run(clone, tmp_path)
    left: tuple[int, ...] = ()
    try:
        noted = writers.alive(slot)
        assert noted
        os.kill(first.pid, signal.SIGTERM)
        first.wait(timeout=20)
        for _ in range(50):
            left = writers.alive(slot)
            if not left:
                break
            time.sleep(0.1)
        assert left == ()
    finally:
        _kill_groups(left)
        _reap(first)


async def test_starting_a_run_id_that_is_still_running_does_not_stop_the_live_run(
    clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    workflow = tmp_path / "w.yaml"
    workflow.write_text(TWO_NODES, encoding="utf-8")
    second: list[dict[str, object]] = []

    async def start() -> dict[str, object]:
        return await app_module.Verbs().run(str(workflow), str(clone), "t", "run-1")

    def second_start() -> None:
        second.append(asyncio.run(start()))

    def live(node: Node, _ctx: Context) -> Outcome:
        if node.id == "change":
            other = threading.Thread(target=second_start)
            other.start()
            other.join()
        return Outcome(ok=True, output="first")

    monkeypatch.setattr(app_module, "wanted_slots", _one_slot)
    monkeypatch.setattr(app_module, "shell", live)
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    result = await start()
    assert [(r["state"], r["kind"]) for r in second] == [("refused", "RunLiveError")]
    assert result["state"] == "done"


def test_a_lease_that_fails_to_reset_gives_the_slot_back(repo: Path) -> None:

    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    with pytest.raises(Exception, match="rev-parse"):
        pool.acquire("no-such-base", label="run-1")
    assert pool.status()[0].state == "free"
    pool.acquire("main", label="run-2")


def test_wanted_slots_is_one_when_just_is_not_on_the_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    monkeypatch.setenv("PATH", str(tmp_path))
    assert wanted_slots(tmp_path) == 1


BOOT = """\
schema: factory.workflow/2
name: boot
version: 1
nodes:
  - id: nothing
    kind: tool
    exec: shell
    argv: [bash, -c, "true"]
"""


def test_a_run_bootstraps_its_slot(tmp_path: Path) -> None:

    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "justfile").write_text('bootstrap:\n    touch "$(git rev-parse --git-path objects)/booted"\n', encoding="utf-8")
    _git(origin, "add", "justfile")
    _git(origin, "commit", "-qm", "justfile")
    _git(tmp_path, "clone", "-q", str(origin), "repo")
    clone = tmp_path / "repo"
    workflow = tmp_path / "w.yaml"
    workflow.write_text(BOOT, encoding="utf-8")
    done = _yose(clone, workflow, "run-1")
    _out, err = done.communicate(timeout=120)
    assert done.returncode == 0, err
    assert (clone / ".git" / "objects" / "booted").exists()


async def test_a_failed_run_does_not_leave_the_factory_without_a_slot(repo: Path, tmp_path: Path) -> None:

    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    journal = SqliteJournal(tmp_path / "j.sqlite")

    def failing(_node: Node, ctx: Context) -> Outcome:
        (ctx.slot / "half.txt").write_text("half", encoding="utf-8")
        return Outcome(ok=False, output="gate failed")

    first = await run_plan(
        _plan(), RunRequest(task="t", run_id="run-1", pool=pool, base="main", journal=journal, guard=_nothing, executors={"shell": failing})
    )
    assert first.state == "failed"
    second = await run_plan(
        _plan(),
        RunRequest(
            task="t2",
            run_id="run-2",
            pool=pool,
            base="main",
            journal=journal,
            guard=_nothing,
            executors={"shell": lambda _n, _c: Outcome(ok=True, output="ok")},
        ),
    )
    assert second.state == "done"
    assert first.parked == "yose/parked/run-1"
    assert _git(repo, "show", "yose/parked/run-1:half.txt") == "half"
    assert second.parked == ""


async def test_running_a_failed_run_id_again_runs_the_failed_node_again(repo: Path, tmp_path: Path) -> None:

    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    journal = SqliteJournal(tmp_path / "j.sqlite")
    calls: list[str] = []

    def flaky(node: Node, _ctx: Context) -> Outcome:
        calls.append(node.id)
        return Outcome(ok=len(calls) > 1, output="network down" if len(calls) == 1 else "ok")

    async def run() -> str:
        result = await run_plan(
            _plan(),
            RunRequest(task="t", run_id="run-1", pool=pool, base="main", journal=journal, guard=_nothing, executors={"shell": flaky}),
        )
        return result.state

    assert await run() == "failed"
    assert await run() == "done"


def test_setup_fetches_the_base_it_is_given_not_always_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "trunk")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "first")
    _git(tmp_path, "clone", "-q", str(origin), "repo")
    workflow = tmp_path / "w.yaml"
    workflow.write_text(BOOT, encoding="utf-8")
    monkeypatch.setattr(app_module, "wanted_slots", _one_slot)
    app_module.setup_agent(str(workflow), str(tmp_path / "repo"), "origin/trunk")


async def test_a_resumed_run_sets_up_from_its_recorded_base_without_the_network(
    clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    workflow = tmp_path / "w.yaml"
    workflow.write_text(BOOT, encoding="utf-8")
    monkeypatch.setattr(app_module, "wanted_slots", _one_slot)
    first = app_module.setup_agent(str(workflow), str(clone), "origin/main")
    commit = _git(clone, "rev-parse", "origin/main").strip()
    await first.journal.append(Entry("r1", fingerprint(BASE_NODE, "", "r1"), commit, 0.0), guard=lambda: None)
    _git(clone, "remote", "set-url", "origin", str(tmp_path / "gone"))
    again = await app_module.setup_for_run(str(workflow), str(clone), "origin/main", "r1")
    assert again.place == first.place
    with pytest.raises(subprocess.CalledProcessError):
        await app_module.setup_for_run(str(workflow), str(clone), "origin/main", "fresh-run")


def test_two_first_starts_at_once_both_get_their_slots(repo: Path) -> None:

    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from yosefactory.slots import Pool\n"
        f"pool = Pool(Path({str(repo)!r}), {ENV!r})\n"
        "sys.stdin.readline()\n"
        "pool.ensure(4, 'HEAD')\n"
    )
    procs = [subprocess.Popen((sys.executable, "-c", code), stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(4)]
    time.sleep(1.0)
    for proc in procs:
        assert proc.stdin is not None
        proc.stdin.write("go\n")
        proc.stdin.flush()
    errors = [proc.communicate(timeout=60)[1] for proc in procs]
    assert [proc.returncode for proc in procs] == [0, 0, 0, 0], "\n".join(e[-300:] for e in errors if e)


def test_a_slot_whose_folder_is_gone_is_made_again_and_nobody_elses_missing_checkout_is_touched(repo: Path, tmp_path: Path) -> None:

    Pool(repo, ENV).ensure(1, "main")
    other = tmp_path / "someone-elses"
    _git(repo, "worktree", "add", "-q", "--detach", str(other), "main")
    shutil.rmtree(repo / ".yose")
    shutil.rmtree(other)
    pool = Pool(repo, ENV)
    assert pool.ensure(1, "main") == ("slot-1",)
    with pool.acquire("main", label="run-2") as lease:
        assert (lease.path / ".git").is_file()
    assert str(other.resolve()) in _git(repo, "worktree", "list", "--porcelain")


def test_a_repository_named_through_a_link_has_its_missing_slot_made_again(repo: Path, tmp_path: Path) -> None:

    link = tmp_path / "link"
    link.symlink_to(repo.parent, target_is_directory=True)
    linked = link / repo.name
    Pool(linked, ENV).ensure(1, "main")
    shutil.rmtree(repo / ".yose")
    pool = Pool(linked, ENV)
    assert pool.ensure(1, "main") == ("slot-1",)
    assert pool.status()[0].path == repo.resolve() / ".yose" / "slots" / "slot-1"
    with pool.acquire("main", label="run-2"):
        pass
