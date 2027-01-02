from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from yosefactory.slots import Pool

if TYPE_CHECKING:
    from pathlib import Path

ENV = {
    **{k: v for k, v in os.environ.items() if k in {"PATH", "HOME"}},
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@x",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@x",
}


def _git(path: Path, *args: str) -> str:
    return subprocess.run(("git", *args), cwd=path, check=True, capture_output=True, text=True, env=ENV).stdout.rstrip()


@pytest.fixture
def pool(tmp_path: Path) -> Pool:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("one", encoding="utf-8")
    (repo / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "first")
    made = Pool(repo, ENV)
    made.ensure(2, "HEAD")
    return made


def _work(slot: Path) -> None:
    _git(slot, "checkout", "-q", "-b", "work/run-1")
    (slot / "b.txt").write_text("committed", encoding="utf-8")
    _git(slot, "add", ".")
    _git(slot, "commit", "-qm", "step one")
    (slot / "a.txt").write_text("edited", encoding="utf-8")
    (slot / "new.txt").write_text("untracked", encoding="utf-8")
    (slot / ".venv").mkdir()
    (slot / ".venv" / "lib").write_text("installed", encoding="utf-8")


def _same_work(slot: Path) -> None:
    assert _git(slot, "symbolic-ref", "HEAD") == "refs/heads/work/run-1"
    assert _git(slot, "log", "-1", "--format=%s") == "step one"
    assert (slot / "b.txt").read_text(encoding="utf-8") == "committed"
    assert _git(slot, "status", "--porcelain").splitlines() == [" M a.txt", "?? new.txt"]
    assert (slot / "a.txt").read_text(encoding="utf-8") == "edited"
    assert (slot / "new.txt").read_text(encoding="utf-8") == "untracked"


def test_a_waiting_runs_work_comes_back_in_another_slot_after_its_own_was_taken(pool: Pool) -> None:
    with pool.acquire("main", label="run-1") as first:
        _work(first.path)
        assert pool.shelve(first, "run-1") == "yose/waiting/run-1"
    assert [s.state for s in pool.status()] == ["free", "free"]
    with pool.acquire("main", label="run-2") as second, pool.acquire("main", label="run-3") as third:
        assert {second.name, third.name} == {"slot-1", "slot-2"}, "both taken while run-1 waits"
        assert not (third.path / "new.txt").exists()
    with pool.acquire("main", label="run-4") as held, pool.resume(first.name, "main", label="run-1") as back:
        assert back.name != held.name
        _same_work(back.path)
        pool.settled("run-1")
    assert _git(back.path, "branch", "--list", "yose/waiting/*") == ""


def test_the_factorys_own_save_of_waiting_and_parked_work_is_by_the_factory_whatever_the_environment_says(pool: Pool) -> None:
    with pool.acquire("main", label="run-1") as first:
        _work(first.path)
        pool.shelve(first, "run-1")
        saved = _git(first.path, "log", "-1", "--format=%an <%ae> / %cn <%ce>", "yose/waiting/run-1")
    with pool.acquire("main", label="run-2") as second:
        (second.path / "left.txt").write_text("left", encoding="utf-8")
        assert pool.park(second, "run-2", "test") == "yose/parked/run-2"
        parked = _git(second.path, "log", "-1", "--format=%an <%ae> / %cn <%ce>", "yose/parked/run-2")
    assert saved == parked == "yose <yose@localhost> / yose <yose@localhost>"


def test_a_waiting_run_gets_its_own_slot_back_with_what_it_installed_when_another_slot_was_free(pool: Pool) -> None:
    with pool.acquire("main", label="run-1") as first:
        _work(first.path)
        pool.shelve(first, "run-1")
    with pool.acquire("main", label="run-2") as other:
        assert other.name != first.name, "the waiting run's slot is offered last"
    with pool.resume(first.name, "main", label="run-1") as back:
        assert back.name == first.name
        _same_work(back.path)
        assert (back.path / ".venv" / "lib").read_text(encoding="utf-8") == "installed"


def test_putting_the_work_back_twice_gives_the_same_slot(pool: Pool) -> None:
    with pool.acquire("main", label="run-1") as first:
        _work(first.path)
        pool.shelve(first, "run-1")
    pool.resume(first.name, "main", label="run-1").release()
    with pool.resume(first.name, "main", label="run-1") as back:
        _same_work(back.path)


def test_a_run_that_did_not_wait_resumes_in_its_slot_as_before(pool: Pool) -> None:
    with pool.acquire("main", label="run-1") as first:
        _work(first.path)
    with pool.resume(first.name, "main", label="run-1") as back:
        assert back.name == first.name
        _same_work(back.path)
