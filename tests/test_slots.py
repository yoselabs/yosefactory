"""Slots: two runs never share one, a dead holder frees it, leftovers block a slot and clean slots are reused."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from yosefactory.slots import NoFreeSlotError, Pool

if TYPE_CHECKING:
    from pathlib import Path

ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}


def _git(repo: Path, *args: str) -> str:
    env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    return subprocess.run(("git", *args), cwd=repo, check=True, capture_output=True, text=True, env=env).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("one", encoding="utf-8")
    _git(path, "add", "a.txt")
    _git(path, "commit", "-qm", "first")
    return path


def test_two_leases_never_share_a_slot_and_a_third_finds_none(repo: Path) -> None:
    pool = Pool(repo, ENV)
    pool.ensure(2, "HEAD")
    first = pool.acquire("HEAD", label="run-1")
    second = pool.acquire("HEAD", label="run-2")
    assert first.path != second.path
    with pytest.raises(NoFreeSlotError):
        pool.acquire("HEAD", label="run-3")
    assert {s.state for s in pool.status()} == {"leased"}
    first.release()
    assert pool.acquire("HEAD", label="run-4").path == first.path  # a released slot is reused


def test_a_slot_with_leftovers_is_blocked_with_a_prompt_and_frees_itself_when_clean(repo: Path) -> None:
    pool = Pool(repo, ENV)
    (name,) = pool.ensure(1, "HEAD")
    slot = repo / ".yose" / "slots" / name
    (slot / "stray.txt").write_text("work worth keeping", encoding="utf-8")
    (status,) = pool.status()
    assert (status.state, status.files) == ("blocked", ("stray.txt",))
    with pytest.raises(NoFreeSlotError) as caught:
        pool.acquire("HEAD", label="run")
    (blocked,) = caught.value.blocked
    assert str(slot) in blocked.prompt
    assert (slot / "stray.txt").exists()  # never cleaned for us
    (slot / "stray.txt").unlink()
    assert pool.status()[0].state == "free"
    assert pool.acquire("HEAD", label="run").path == slot


def test_a_lease_moves_the_slot_to_the_base(repo: Path) -> None:
    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    (repo / "a.txt").write_text("two", encoding="utf-8")
    _git(repo, "commit", "-qam", "second")
    lease = pool.acquire("main", label="run")
    assert (lease.path / "a.txt").read_text(encoding="utf-8") == "two"


def test_a_holder_that_dies_frees_its_slot(repo: Path) -> None:
    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    code = (
        "import sys, os\n"
        "from pathlib import Path\n"
        "from yosefactory.slots import Pool\n"
        f"Pool(Path({str(repo)!r}), {ENV!r}).acquire('HEAD', label='doomed')\n"
        "print('held', flush=True)\n"
        "os._exit(0)\n"
    )
    out = subprocess.run((sys.executable, "-c", code), check=True, capture_output=True, text=True).stdout
    assert out.strip() == "held"
    assert pool.status()[0].state == "free"


def test_a_resumed_run_takes_back_its_own_slot_with_its_work_in_it(repo: Path) -> None:
    pool = Pool(repo, ENV)
    (name,) = pool.ensure(1, "HEAD")
    first = pool.acquire("HEAD", label="run-1")
    (first.path / "work.txt").write_text("half done", encoding="utf-8")
    first.release()  # the run died: its slot is dirty, so a fresh lease would refuse it
    with pytest.raises(NoFreeSlotError):
        pool.acquire("HEAD", label="other")
    again = pool.reacquire(name, label="run-1")
    assert (again.path / "work.txt").read_text(encoding="utf-8") == "half done"
    with pytest.raises(NoFreeSlotError):
        pool.reacquire(name, label="run-2")  # held now
    with pytest.raises(NoFreeSlotError):
        pool.reacquire("slot-9", label="run-3")  # no such slot


def test_a_slot_whose_folder_is_gone_is_added_again(repo: Path) -> None:
    pool = Pool(repo, ENV)
    (name,) = pool.ensure(1, "HEAD")
    slot = repo / ".yose" / "slots" / name
    shutil.rmtree(slot)  # git still lists the worktree, and refuses to add it until pruned
    assert name in _git(repo, "worktree", "list")
    pool.ensure(1, "HEAD")
    assert (slot / "a.txt").read_text(encoding="utf-8") == "one"
    assert pool.acquire("HEAD", label="run").path == slot


def test_a_slot_whose_git_record_was_pruned_is_attached_again(repo: Path) -> None:
    pool = Pool(repo, ENV)
    (name,) = pool.ensure(1, "HEAD")
    slot = repo / ".yose" / "slots" / name
    shutil.rmtree(repo / ".git" / "worktrees" / name)
    pool.ensure(1, "HEAD")
    assert _git(slot, "rev-parse", "--show-toplevel") == str(slot.resolve())
    assert pool.status()[0].state == "free"
    assert pool.acquire("HEAD", label="run").path == slot


def test_a_broken_slot_with_uncommitted_files_keeps_them_and_is_blocked(repo: Path) -> None:
    pool = Pool(repo, ENV)
    (name,) = pool.ensure(1, "HEAD")
    slot = repo / ".yose" / "slots" / name
    (slot / "a.txt").write_text("edited", encoding="utf-8")
    (slot / "stray.txt").write_text("work worth keeping", encoding="utf-8")
    (slot / ".git").unlink()
    pool.ensure(1, "HEAD")
    assert (slot / "a.txt").read_text(encoding="utf-8") == "edited"  # healed around the files, never over them
    assert (slot / "stray.txt").read_text(encoding="utf-8") == "work worth keeping"
    (status,) = pool.status()
    assert (status.state, status.files) == ("blocked", ("a.txt", "stray.txt"))
    with pytest.raises(NoFreeSlotError):
        pool.acquire("HEAD", label="run")
