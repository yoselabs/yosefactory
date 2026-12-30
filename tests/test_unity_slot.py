"""A slot's Library is seeded, warmed and stamped once, and a launch that did not end by itself leaves it suspect, not ready."""

from __future__ import annotations

import json
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from yosefactory.unity import slot
from yosefactory.unity.__main__ import main
from yosefactory.unity.editor import EDITOR_ENV, ERROR, UnityError, find_project

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from yosefactory.unity.editor import Editor

TARGET = "osxuniversal"


def nobody() -> str:
    return "  1 /sbin/launchd\n"


def test_prepare_warms_a_cold_slot_once_and_again_when_packages_change(
    tmp_path: Path, make_project: Callable[..., Path], make_editor: Callable[..., Editor]
) -> None:
    root = make_project(tmp_path / "p")
    editor = make_editor(root)
    where = slot.state_dir(editor.project)
    assert slot.state(editor.project, where, TARGET, ps=nobody) == "cold"
    first = slot.prepare(editor, where, 30, ps=nobody)
    assert (first.before, first.ready, first.seeded) == ("cold", True, False)
    assert slot.state(editor.project, where, TARGET, ps=nobody) == "ready"
    again = slot.prepare(editor, where, 30, ps=nobody)
    assert (again.before, again.outcome, again.ready) == ("ready", None, True)
    (root / "Packages").mkdir()
    (root / "Packages" / "manifest.json").write_text("{}", encoding="utf-8")
    assert slot.state(editor.project, where, TARGET, ps=nobody) == "stale"
    assert slot.prepare(editor, where, 30, ps=nobody).before == "stale"
    assert slot.state(editor.project, where, TARGET, ps=nobody) == "ready"


def test_a_killed_launch_leaves_the_slot_suspect_and_twice_sets_the_library_aside(
    tmp_path: Path, make_project: Callable[..., Path], make_editor: Callable[..., Editor]
) -> None:
    root = make_project(tmp_path / "p")
    where = slot.state_dir(find_project(root))
    for _ in range(2):
        killed = slot.prepare(make_editor(root, "killed"), where, 0.5, ps=nobody)
        assert (killed.ready, killed.outcome.kind if killed.outcome else "") == (False, "timeout")
        assert slot.state(find_project(root), where, TARGET, ps=nobody) == "suspect"
    assert (root / "Temp" / "UnityLockfile").exists()  # the dead Editor's lock; the next launch clears it
    healed = slot.prepare(make_editor(root), where, 30, ps=nobody)
    assert healed.ready
    assert healed.set_aside.startswith(str(root / "Library.broken-"))
    assert (root / "Library" / "ArtifactDB").read_text(encoding="utf-8") == "done"
    assert slot.state(find_project(root), where, TARGET, ps=nobody) == "ready"


def test_a_base_that_does_not_compile_stamps_nothing_and_is_not_suspect(
    tmp_path: Path, make_project: Callable[..., Path], make_editor: Callable[..., Editor]
) -> None:
    root = make_project(tmp_path / "p")
    where = slot.state_dir(find_project(root))
    broken = slot.prepare(make_editor(root, "compile_error"), where, 30, ps=nobody)
    assert (broken.ready, broken.outcome.kind if broken.outcome else "") == (False, "compile")
    assert slot.state(find_project(root), where, TARGET, ps=nobody) == "stale"


def test_seed_copies_a_warm_library_and_refuses_one_that_is_open(
    tmp_path: Path, make_project: Callable[..., Path], make_editor: Callable[..., Editor]
) -> None:
    warm = make_project(tmp_path / "warm")
    slot.prepare(make_editor(warm), slot.state_dir(find_project(warm)), 30, ps=nobody)
    root = make_project(tmp_path / "p")
    editor = make_editor(root)
    done = slot.prepare(editor, slot.state_dir(editor.project), 30, seed_from=warm / "Library", ps=nobody)
    assert (done.seeded, done.ready) == (True, True)
    assert not (root / "Library.seeding").exists()
    log = next(slot.state_dir(editor.project).glob("compile-*.log")).read_text(encoding="utf-8")
    assert "Start importing" not in log  # the seeded Library was used: the fake imports only when there is none
    other = find_project(make_project(tmp_path / "other"))
    (warm / "Temp").mkdir(exist_ok=True)
    (warm / "Temp" / "UnityLockfile").write_text("", encoding="utf-8")
    with pytest.raises(UnityError, match="can be copied now"):
        slot.seed(other, warm / "Library")
    with pytest.raises(UnityError, match="already has a Library"):
        slot.seed(editor.project, warm / "Library")


def test_an_open_editor_makes_the_slot_busy_and_nothing_is_started(
    tmp_path: Path, make_project: Callable[..., Path], make_editor: Callable[..., Editor]
) -> None:
    root = make_project(tmp_path / "slot-1")
    editor = make_editor(root)
    where = slot.state_dir(editor.project)

    def one_open() -> str:
        return f" 77 /Applications/Unity/Unity -projectpath {root} -useHub\n 78 /x/Unity -batchmode -projectPath {root}0 -quit\n"

    assert slot.running(editor.project, ps=one_open) == 77
    assert slot.running(find_project(make_project(tmp_path / "slot-2")), ps=one_open) is None
    assert slot.state(editor.project, where, TARGET, ps=one_open) == "busy"
    with pytest.raises(UnityError, match="cannot be prepared"):
        slot.prepare(editor, where, 30, ps=one_open)
    with pytest.raises(UnityError, match="pid 77"):
        slot.guarded(editor.project, where, "compile", lambda: editor.compile(30), ps=one_open)
    assert not (root / "Library").exists()


def test_command_line_refuses_checks_until_prepared_then_reports(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    make_project: Callable[..., Path],
    make_editor: Callable[..., Editor],
) -> None:
    root = make_project(tmp_path / "p", probe=True)
    monkeypatch.setenv(EDITOR_ENV, str(make_editor(root).binary))
    base = ["--project", str(root), "--target", TARGET, "--timeout", "30"]
    assert main([*base, "compile"]) == 3
    assert "not-ready" in capsys.readouterr().out
    assert main([*base, "prepare"]) == 0
    assert main([*base, "state"]) == 0
    assert "ready" in capsys.readouterr().out
    assert main([*base, "compile"]) == 0
    assert main([*base, "test", "--platform", "EditMode"]) == 0
    last = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (last["verdict"], last["total"]) == ("pass", 3)
    assert main([*base, "shot", "--out", str(tmp_path / "s.png")]) == 0
    binary = tmp_path / "scenario-editor"
    fake = make_editor(root).binary

    def scenario(name: str) -> None:
        text = fake.read_text()
        binary.write_text(
            text.replace('scenario = flag(args, "-fakeScenario") or os.environ.get("FAKE_UNITY", "ok")', f"scenario = {name!r}")
        )
        binary.chmod(0o755)
        monkeypatch.setenv(EDITOR_ENV, str(binary))

    scenario("tests_fail")
    assert main([*base, "test"]) == 1
    scenario("no_results")
    assert main([*base, "test"]) == EXIT_ERROR
    assert main([*base, "compile"]) == EXIT_ERROR  # the run that proved nothing left the slot suspect
    assert main(["--project", str(tmp_path), "state"]) == EXIT_ERROR
    assert main([*base, "preflight"]) == 1


EXIT_ERROR = {ERROR: 3}[ERROR]


def test_command_line_help_prints_usage_and_an_unknown_flag_is_refused(tmp_path: Path) -> None:
    for module in ("yosefactory.unity",):
        shown = subprocess.run((sys.executable, "-m", module, "--help"), check=False, capture_output=True, text=True, cwd=tmp_path)
        assert shown.returncode == 0
        assert "usage: python -m yosefactory.unity" in shown.stdout
        assert list(tmp_path.iterdir()) == []
        assert subprocess.run((sys.executable, "-m", module, "--nope"), check=False, capture_output=True, cwd=tmp_path).returncode == 2
