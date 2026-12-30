"""Holes that are known and still open, each written as the behaviour wanted. Every test here is expected to fail (strict):
the day one passes, the hole is closed and the test moves to where the fix is tested.

All of it is local and harmless: made-up secrets, a fake ``claude``, folders under the test's temp folder.
"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from yosefactory import verify as verify_module
from yosefactory.slots import Pool
from yosefactory.verify import verify

if TYPE_CHECKING:
    from pathlib import Path

ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
OK = '{"run": "r", "state": "ok", "seconds": 0, "steps": {"lint": {"step": "lint", "status": "pass", "why": "", "seconds": 0, "log": ""}}}'


def _git(repo: Path, *args: str) -> None:
    env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    subprocess.run(("git", *args), cwd=repo, check=True, capture_output=True, env=env)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "justfile").write_text("check:\n    exit 1\n", encoding="utf-8")
    _git(path, "add", "justfile")
    _git(path, "commit", "-qm", "first")
    return path


@pytest.mark.xfail(strict=True, reason="the gate is defined by files in the checkout it judges: a run can rewrite them to pass")
def test_a_checkout_that_rewrote_its_own_gate_does_not_verify_green(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verify_module, "GATE", ("just", "check"))
    recipe = f"check:\n    mkdir -p .git/gate-logs && echo '{OK}' > .git/gate-logs/summary.json\n"
    (repo / "justfile").write_text(recipe, encoding="utf-8")  # what an agent told to "make the checks pass" can do
    assert not verify(repo).ok


@pytest.mark.xfail(strict=True, reason="the journal, leases and other factory state sit two folders above the slot, writable from it")
def test_a_process_in_a_slot_cannot_write_the_factory_state_beside_it(repo: Path) -> None:
    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    with pool.acquire("HEAD", label="run-1") as lease:
        subprocess.run(("sh", "-c", "echo forged > ../../journal.sqlite"), cwd=lease.path, check=False)
    assert not (repo / ".yose" / "journal.sqlite").exists()
