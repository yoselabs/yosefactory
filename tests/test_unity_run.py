"""``yose-unity`` as a workflow node: settings from origin/main, a seeded and prepared slot, a seat per Editor, nothing left to commit."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest
from any_lease import Leases, OwnLimit
from any_workflow import compile_plan, load

from yosefactory.executors import shell
from yosefactory.runner import Context
from yosefactory.unity import run, slot
from yosefactory.unity.editor import EDITOR_ENV, PROBE, UnityError, find_project

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from yosefactory.unity.editor import Editor

GIT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
TOML = '[run]\nwhere = "direct"\n\n[unity]\nproject = "client"\ntarget = "osxuniversal"\n'
WORKFLOW = """\
schema: factory.workflow/2
name: w
version: 1
nodes:
  - id: unity
    kind: gate
    exec: shell
    argv: [yose-unity, test, EditMode]
    timeout_s: 60
"""


def git(root: Path, *args: str) -> str:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(root), **GIT}
    return subprocess.run(("git", *args), cwd=root, check=True, env=env, capture_output=True, text=True).stdout


@pytest.fixture
def game(tmp_path: Path, make_project: Callable[..., Path], make_editor: Callable[..., Editor]) -> tuple[Path, Path, dict[str, str]]:
    """A repository with a Unity project in ``client/``, its settings on origin/main, a worktree slot, and the ambient environment."""
    repo = tmp_path / "repo"
    make_project(repo / "client")
    (repo / "yose.toml").write_text(TOML, encoding="utf-8")
    (repo / ".gitignore").write_text("Library/\nTemp/\nLogs/\n", encoding="utf-8")
    for args in (("init", "-q", "-b", "main"), ("add", "."), ("commit", "-qm", "base"), ("update-ref", "refs/remotes/origin/main", "HEAD")):
        git(repo, *args)
    git(repo, "worktree", "add", "-q", str(tmp_path / "slot-1"), "HEAD")
    ambient = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path / "home"), EDITOR_ENV: str(make_editor(repo / "client").binary)}
    return repo, tmp_path / "slot-1", ambient


def test_settings_are_parsed_or_refused() -> None:
    assert run.parse("[run]\n") is None
    assert run.parse(TOML) == run.Settings("client", "osxuniversal", 2, "slot")
    for bad in ('[unity]\nproject = "../x"', "[unity]\neditors = 0", '[unity]\nprobe = "commit"', "[unity"):
        with pytest.raises(UnityError):
            run.parse(bad)


def test_a_slot_is_seeded_from_the_main_checkout_prepared_checked_and_left_clean(game: tuple[Path, Path, dict[str, str]]) -> None:
    repo, checkout, ambient = game
    assert run.node(("yose-unity", "prepare"), repo, timeout=60, ambient=ambient)[0]
    ok, text = run.node(("yose-unity", "test", "EditMode"), checkout, timeout=60, ambient=ambient)
    assert ok, text
    assert "tests: 3 passed" in text
    project = find_project(checkout / "client")
    assert (project.root / PROBE).is_file()
    assert slot.state(project, slot.state_dir(project), "osxuniversal") == "ready"
    logs = "".join(p.read_text(encoding="utf-8") for p in slot.state_dir(project).glob("compile-*.log"))
    assert "Start importing" not in logs  # the Library came from the main checkout; the fake imports only when there is none
    assert git(checkout, "status", "--porcelain") == ""
    assert run.node(("yose-unity", "compile"), checkout, timeout=60, ambient=ambient)[0]
    (checkout / "client" / "Assets" / "A.cs").write_text("class A { COMPILE_ERROR }", encoding="utf-8")
    ok, text = run.node(("yose-unity", "compile"), checkout, timeout=60, ambient=ambient)
    assert not ok
    assert "fail (compile)" in text
    assert "error CS1002" in text


def test_refusals_say_error_and_start_no_editor(game: tuple[Path, Path, dict[str, str]], tmp_path: Path) -> None:
    repo, checkout, ambient = game
    assert "unknown verb" in run.node(("yose-unity", "launch"), checkout, timeout=5, ambient=ambient)[1]
    assert "is not a commit" in run.node(("yose-unity", "compile"), checkout, timeout=5, ambient=ambient, ref="origin/nope")[1]
    ok, text = run.node(("yose-unity", "preflight"), checkout, timeout=5, ambient=ambient)
    assert not ok
    assert "Force Text" in text
    (repo / "yose.toml").write_text("[run]\n", encoding="utf-8")
    git(repo, "commit", "-qam", "no unity")
    ok, text = run.node(("yose-unity", "compile"), checkout, timeout=5, ambient=ambient, ref="main")
    assert (ok, text) == (False, "unity compile: error (refused): yose.toml on main has no [unity] table")
    assert not (checkout / "client" / "Library").exists()
    assert list(tmp_path.glob("home/**/*.lock")) == []


def test_a_taken_seat_is_an_error_after_the_wait_not_a_second_editor(game: tuple[Path, Path, dict[str, str]], tmp_path: Path) -> None:
    _, checkout, ambient = game
    seats = tmp_path / "seats"
    with Leases(seats).acquire(run.SEAT, OwnLimit(2), label="a"), Leases(seats).acquire(run.SEAT, OwnLimit(2), label="b"):
        ok, text = run.node(("yose-unity", "compile"), checkout, timeout=1, ambient=ambient, seats=seats)
    assert not ok
    assert "error (no-seat)" in text
    assert not (checkout / "client" / "Library").exists()


def test_the_shell_executor_runs_a_yose_unity_node_itself(game: tuple[Path, Path, dict[str, str]], monkeypatch: pytest.MonkeyPatch) -> None:
    _, checkout, ambient = game
    for name, value in ambient.items():
        monkeypatch.setenv(name, value)
    outcome = shell(compile_plan(load(WORKFLOW)).steps[0].node, Context("t", checkout, {}, "", 1, "run-1"))
    assert outcome.ok, outcome.output
    assert "tests: 3 passed" in outcome.output
