"""Editor runs against the fake Unity command: every verdict rests on what the run left, and a doubtful run is never a pass."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

import pytest
from any_sandbox import check

from yosefactory.unity.editor import ERROR, FAIL, PASS, UnityError, editor_for, find_project, launch, render, scan

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from yosefactory.unity.editor import Editor


def test_project_and_editor_are_found_or_refused_with_a_reason(tmp_path: Path, make_project: Callable[..., Path]) -> None:
    project = find_project(make_project(tmp_path / "p"))
    assert project.version == "6000.7.1f1"
    with pytest.raises(UnityError, match="not a Unity project"):
        find_project(tmp_path)
    with pytest.raises(UnityError, match=r"unity install 6000\.7\.1f1"):
        editor_for(project, {})


def test_compile_passes_on_exit_alone_without_the_probe_and_on_its_proof_with_it(
    tmp_path: Path, make_project: Callable[..., Path], make_editor: Callable[..., Editor]
) -> None:
    plain = make_editor(make_project(tmp_path / "plain")).compile(30)
    assert (plain.verdict, plain.proof) == (PASS, "exit")
    proved = make_editor(make_project(tmp_path / "probe", probe=True)).compile(30)
    assert (proved.verdict, proved.proof) == (PASS, "probe")


@pytest.mark.parametrize("scenario", ["no_proof", "stale_proof"])
def test_compile_with_the_probe_is_an_error_when_this_launch_left_no_proof(
    tmp_path: Path, scenario: str, make_project: Callable[..., Path], make_editor: Callable[..., Editor]
) -> None:
    outcome = make_editor(make_project(tmp_path / "p", probe=True), scenario).compile(30)
    assert (outcome.verdict, outcome.kind) == (ERROR, "no-proof")


@pytest.mark.parametrize("scenario", ["compile_error", "compile_error_exit0"])
def test_compiler_errors_fail_whatever_the_exit_code_and_are_listed_once(
    tmp_path: Path, scenario: str, make_project: Callable[..., Path], make_editor: Callable[..., Editor]
) -> None:
    outcome = make_editor(make_project(tmp_path / "p"), scenario).compile(30)
    assert (outcome.verdict, outcome.kind) == (FAIL, "compile")
    assert outcome.errors == ("Assets/Broken.cs(1,1): error CS1002: ; expected",)
    assert "error CS1002" in render(outcome)


def test_licence_lock_and_timeout_are_errors_not_failures(
    tmp_path: Path, make_project: Callable[..., Path], make_editor: Callable[..., Editor]
) -> None:
    root = make_project(tmp_path / "p")
    assert make_editor(root, "licence").compile(30).kind == "licence"
    (root / "Temp").mkdir()
    (root / "Temp" / "UnityLockfile").write_text("", encoding="utf-8")
    locked = make_editor(root).compile(30)
    assert (locked.verdict, locked.kind) == (ERROR, "locked")
    (root / "Temp" / "UnityLockfile").unlink()
    hung = make_editor(root, "hang").compile(0.5)
    assert (hung.verdict, hung.kind, hung.exit_code) == (ERROR, "timeout", None)
    assert "says nothing about the change" in render(hung)


def test_tests_pass_and_fail_from_the_result_file(
    tmp_path: Path, make_project: Callable[..., Path], make_editor: Callable[..., Editor]
) -> None:
    root = make_project(tmp_path / "p")
    passed = make_editor(root).tests("EditMode", 30)
    assert (passed.verdict, passed.total, passed.passed) == (PASS, 3, 3)
    failed = make_editor(root, "tests_fail").tests("PlayMode", 30, only="Suite")
    assert (failed.verdict, failed.kind, failed.failed) == (FAIL, "tests", 1)
    assert failed.failures[0].name == "Suite.Breaks0"
    text = render(failed)
    assert "FAILED Suite.Breaks0" in text
    assert "But was: 2" in text
    with pytest.raises(UnityError):
        make_editor(root).tests("Player", 30)


@pytest.mark.parametrize(("scenario", "kind"), [("no_results", "no-results"), ("tests_none", "no-tests"), ("tests_exit1", "abort")])
def test_a_test_run_that_proves_nothing_is_an_error(
    tmp_path: Path, scenario: str, kind: str, make_project: Callable[..., Path], make_editor: Callable[..., Editor]
) -> None:
    outcome = make_editor(make_project(tmp_path / "p"), scenario).tests("EditMode", 30)
    assert (outcome.verdict, outcome.kind) == (ERROR, kind)


def test_shot_needs_the_probe_and_a_real_png(tmp_path: Path, make_project: Callable[..., Path], make_editor: Callable[..., Editor]) -> None:
    with pytest.raises(UnityError, match="probe"):
        make_editor(make_project(tmp_path / "plain")).shot(tmp_path / "a.png", 30)
    root = make_project(tmp_path / "p", probe=True)
    good = make_editor(root).shot(tmp_path / "a.png", 30, scene="Assets/Main.unity")
    assert (good.verdict, good.evidence) == (PASS, str(tmp_path / "a.png"))
    missing = make_editor(root, "no_png").shot(tmp_path / "b.png", 30)
    assert (missing.verdict, missing.kind) == (ERROR, "no-evidence")


def test_scan_reads_the_licence_line_that_is_harmless_as_no_trouble() -> None:
    assert scan("[Licensing::Module] Error: Access token is unavailable; failed to update\nok") == ("", ())
    assert scan("x\nNo valid Unity Editor license found\nerror CS0103: y")[0] == "licence"


def test_editor_launch_is_boxed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if why := check():
        pytest.skip(why)
    home, project = tmp_path / "home", tmp_path / "project"
    home.mkdir()
    project.mkdir()
    (home / "private").write_text("secret")
    exe = tmp_path / "editor"
    exe.write_text(f"""#!{sys.executable}
import os, pathlib
assert not pathlib.Path({str(home / "private")!r}).exists()
assert 'SSH_AUTH_SOCK' not in os.environ
pathlib.Path({str(project / "compiled")!r}).write_text('yes')
""")
    exe.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SSH_AUTH_SOCK", "owner")
    assert launch((str(exe), "-projectPath", str(project)), dict(os.environ), 10) == 0
    assert (project / "compiled").is_file()
