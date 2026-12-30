"""Bootstrap runs once per slot, again when its inputs change, and a failure leaves the slot unready."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest
from any_sandbox import check

from yosefactory import bootstrap, repo_box
from yosefactory.bootstrap import BOOTSTRAP, BootstrapError, _run, prepare, wanted_slots
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from pathlib import Path

ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    (repo / "uv.lock").write_text("v1", encoding="utf-8")
    (repo / "justfile").write_text("bootstrap:\n  true\n", encoding="utf-8")
    for args in (("init", "-q", "-b", "main"), ("add", "."), ("commit", "-qm", "first")):
        subprocess.run(("git", *args), cwd=repo, check=True, env=env)
    return repo


def test_bootstrap_runs_once_per_slot_and_again_when_its_inputs_change(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    calls: list[tuple[tuple[str, ...], Path]] = []

    def run(argv: tuple[str, ...], cwd: Path) -> tuple[int, str]:
        calls.append((argv, cwd))
        return 0, ""

    with pool.acquire("HEAD", label="r1") as lease:
        assert prepare(lease, run=run) is True
        assert prepare(lease, run=run) is False  # same inputs: ready
        (lease.path / "uv.lock").write_text("v2", encoding="utf-8")
        assert prepare(lease, run=run) is True  # lock changed: invalidated
    assert [argv for argv, _ in calls] == [BOOTSTRAP, BOOTSTRAP]
    assert all(cwd == lease.path for _, cwd in calls)


def test_a_failed_bootstrap_raises_and_leaves_the_slot_unready(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    with pool.acquire("HEAD", label="r1") as lease:
        with pytest.raises(BootstrapError) as caught:
            prepare(lease, run=lambda _argv, _cwd: (1, "no network"))
        assert caught.value.output == "no network"
        assert prepare(lease, run=lambda _argv, _cwd: (0, "")) is True  # nothing was recorded by the failure


def test_the_repo_says_how_many_slots_it_wants(tmp_path: Path) -> None:
    assert wanted_slots(tmp_path, run=lambda _a, _c: (0, "3\n")) == 3
    assert wanted_slots(tmp_path, run=lambda _a, _c: (1, "error: unknown variable")) == 1
    assert wanted_slots(tmp_path, run=lambda _a, _c: (0, "nonsense")) == 1


def test_evaluation_is_boxed_and_cannot_read_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if why := check():
        pytest.skip(why)
    home = tmp_path / "home"
    home.mkdir()
    (home / "private").write_text("secret")
    repo = _repo(tmp_path)
    (repo / "justfile").write_text(f"yose_slots := `cat {home}/private`\nbootstrap:\n    true\n")
    monkeypatch.setenv("HOME", str(home))
    code, output = _run(("just", "--evaluate", "yose_slots"), repo)
    assert code != 0 and "secret" not in output


@pytest.mark.parametrize("missing_just", [False, True])
def test_slot_evaluation_never_falls_back_when_the_sandbox_is_unenforceable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing_just: bool
) -> None:
    if missing_just:
        monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(repo_box.agent_box, "check", lambda: "test sandbox unavailable")
    with pytest.raises(BootstrapError) as caught:
        wanted_slots(tmp_path)
    assert "test sandbox unavailable" in caught.value.output


def test_a_boxed_missing_command_result_defaults_to_one_slot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def run(argv: tuple[str, ...], cwd: Path, **_kwargs: object) -> tuple[int, str]:
        calls.append((argv, cwd))
        return 127, "just: not found"

    monkeypatch.setattr(bootstrap.repo_box, "run", run)
    assert wanted_slots(tmp_path) == 1
    assert calls == [(bootstrap.COUNT, tmp_path)]
