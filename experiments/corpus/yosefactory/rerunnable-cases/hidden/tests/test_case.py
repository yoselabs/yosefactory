"""A case restores to the same commit and environment every time, and a slot that differs is refused, not quietly used."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from yosefactory.case import DriftError, capture, load, restore
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from pathlib import Path

ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
OK = (0, "")


def _git(repo: Path, *args: str) -> str:
    env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    return subprocess.run(("git", *args), cwd=repo, check=True, capture_output=True, text=True, env=env).stdout.strip()


def _commit(repo: Path, lock: str) -> str:
    (repo / "uv.lock").write_text(lock, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", lock)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "justfile").write_text("bootstrap:\n  true\n", encoding="utf-8")
    _commit(path, "v1")
    return path


def test_capture_pins_the_commit_and_the_same_inputs_give_the_same_id(repo: Path, tmp_path: Path) -> None:
    first = capture(repo, "main", "fix the bug", root=tmp_path / "cases")
    _commit(repo, "v2")  # main moves on; the case does not
    again = capture(repo, first.base, "fix the bug", root=tmp_path / "cases")
    assert again == first
    assert load(first.id, root=tmp_path / "cases") == first
    assert capture(repo, first.base, "another task", root=tmp_path / "cases").id != first.id


def test_restore_twice_starts_from_the_same_commit_and_bootstraps_once(repo: Path, tmp_path: Path) -> None:
    case = capture(repo, "main", "fix the bug", root=tmp_path / "cases")
    pool = Pool(repo, ENV)
    pool.ensure(1, case.base)
    _commit(repo, "v2")  # the repo moves on between trials
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], _cwd: Path) -> tuple[int, str]:
        calls.append(argv)
        return OK

    with_trials = []
    for _ in range(2):
        lease, trial = restore(pool, case, label="trial", root=tmp_path / "cases", run=run)
        with_trials.append((_git(lease.path, "rev-parse", "HEAD"), trial))
        (lease.path / "scratch.txt").write_text("x", encoding="utf-8")  # a run leaves work behind
        lease.release()
        (lease.path / "scratch.txt").unlink()
    assert [head for head, _ in with_trials] == [case.base, case.base]
    assert [t.number for _, t in with_trials] == [1, 2]
    assert [t.bootstrapped for _, t in with_trials] == [True, False]
    assert len(calls) == 1


def test_restore_refuses_a_case_whose_environment_inputs_changed(repo: Path, tmp_path: Path) -> None:
    case = capture(repo, "main", "fix the bug", root=tmp_path / "cases")
    drifted = type(case)(case.id, case.base, case.task, "0" * 64, case.inputs)
    pool = Pool(repo, ENV)
    pool.ensure(1, case.base)
    with pytest.raises(DriftError):
        restore(pool, drifted, label="trial", root=tmp_path / "cases", run=lambda *_: OK)
    lease, _ = restore(pool, case, label="trial", root=tmp_path / "cases", run=lambda *_: OK)  # the slot was released
    lease.release()
