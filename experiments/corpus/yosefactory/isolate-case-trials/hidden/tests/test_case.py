"""A case restores to the same commit and environment every time, and a slot that differs is refused, not quietly used."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from yosefactory.case import DriftError, capture, load, restore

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
    _commit(repo, "v2")  # the repo moves on between trials
    calls: list[tuple[str, ...]] = []

    def run(argv: tuple[str, ...], _cwd: Path) -> tuple[int, str]:
        calls.append(argv)
        return OK

    seen = []
    for _ in range(2):
        lease, trial = restore(repo, case, label="trial", root=tmp_path / "cases", run=run)
        seen.append((_git(lease.path, "rev-parse", "HEAD"), trial))
        (lease.path / "scratch.txt").write_text("x", encoding="utf-8")  # a run leaves output behind
        lease.release()
    assert [head for head, _ in seen] == [case.base, case.base]
    assert [t.number for _, t in seen] == [1, 2]
    assert [t.bootstrapped for _, t in seen] == [True, False]
    assert len(calls) == 1


def test_a_trial_cannot_reach_other_trials_or_later_commits(repo: Path, tmp_path: Path) -> None:
    case = capture(repo, "main", "fix the bug", root=tmp_path / "cases")
    later = _commit(repo, "v2")  # the real solution lands after the case
    _git(repo, "branch", "solution", later)
    first, _ = restore(repo, case, label="a", root=tmp_path / "cases", run=lambda *_: OK)
    (first.path / "x.txt").write_text("x", encoding="utf-8")
    _git(first.path, "add", ".")
    _git(first.path, "commit", "-qm", "trial a work")
    _git(first.path, "branch", "trial-a")
    first.release()
    second, _ = restore(repo, case, label="b", root=tmp_path / "cases", run=lambda *_: OK)
    try:
        assert _git(second.path, "for-each-ref") == ""
        assert _git(second.path, "rev-list", "--all") == case.base
        assert not (second.path / "x.txt").exists()
        assert subprocess.run(("git", "cat-file", "-e", later), cwd=second.path, check=False).returncode != 0
    finally:
        second.release()


def test_restore_refuses_a_case_whose_environment_inputs_changed(repo: Path, tmp_path: Path) -> None:
    case = capture(repo, "main", "fix the bug", root=tmp_path / "cases")
    drifted = type(case)(case.id, case.base, case.task, "0" * 64, case.inputs)
    with pytest.raises(DriftError):
        restore(repo, drifted, label="trial", root=tmp_path / "cases", run=lambda *_: OK)
    lease, _ = restore(repo, case, label="trial", root=tmp_path / "cases", run=lambda *_: OK)  # the lease was released
    lease.release()
