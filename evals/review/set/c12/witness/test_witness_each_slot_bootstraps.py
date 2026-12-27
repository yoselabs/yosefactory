"""Every slot of the pool gets its own bootstrap run."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

from yosefactory.bootstrap import prepare
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from pathlib import Path

ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}


def test_a_second_slot_is_bootstrapped_too(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    (repo / "uv.lock").write_text("v1", encoding="utf-8")
    (repo / "justfile").write_text("bootstrap:\n  true\n", encoding="utf-8")
    for args in (("init", "-q", "-b", "main"), ("add", "."), ("commit", "-qm", "first")):
        subprocess.run(("git", *args), cwd=repo, check=True, env=env)
    pool = Pool(repo, ENV)
    pool.ensure(2, "HEAD")
    ran: list[Path] = []

    def run(_argv: tuple[str, ...], cwd: Path) -> tuple[int, str]:
        ran.append(cwd)
        return 0, ""

    with pool.acquire("HEAD", label="r1") as first, pool.acquire("HEAD", label="r2") as second:
        assert first.path != second.path
        assert prepare(first, run=run) is True
        assert prepare(second, run=run) is True
    assert ran == [first.path, second.path]
