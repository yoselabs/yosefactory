"""Verification reads the summary the gate leaves; it never trusts an old one or an exit code alone."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest
from gate_runner.runlog import RunLog

from yosefactory import box
from yosefactory.verify import GATE, VerifyError, failure_report, read_summary, verify

if TYPE_CHECKING:
    from pathlib import Path


def _summary(log: Path, state: str = "FAIL") -> str:
    steps = {
        "lint": {"step": "lint", "status": "pass", "why": "ran", "seconds": 1, "log": ""},
        "test": {"step": "test", "status": "fail", "why": "tests changed", "seconds": 12, "log": str(log)},
    }
    return json.dumps({"run": "r1", "state": state, "seconds": 13, "steps": steps})


def _repo(tmp_path: Path) -> Path:
    subprocess.run(("git", "init", "-q", str(tmp_path)), check=True)
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "base")
    return tmp_path


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-c", "user.name=t", "-c", "user.email=t@t", *args), cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_read_summary_gives_the_state_and_the_failed_steps(tmp_path: Path) -> None:
    log = tmp_path / "test.log"
    log.write_text("\n".join(f"line {i}" for i in range(100)), encoding="utf-8")
    result = read_summary(_summary(log))
    assert not result.ok
    assert [s.name for s in result.failed] == ["test"]
    report = failure_report(result, lines=3)
    assert "## test: fail (tests changed)" in report
    assert report.endswith("line 99")
    assert "line 96" not in report  # only the tail


def test_an_unreadable_summary_is_an_error() -> None:
    with pytest.raises(VerifyError):
        read_summary("{not json")
    with pytest.raises(VerifyError):
        read_summary(json.dumps({"run": "r1"}))


def test_verify_runs_the_gate_and_reads_the_new_summary(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    gate_dir = repo / ".git" / "gate-logs"
    gate_dir.mkdir()
    (gate_dir / "summary.json").write_text(_summary(tmp_path / "x.log", "ok"), encoding="utf-8")  # an old run's result
    ran: list[tuple[str, ...]] = []

    def spawn(argv: tuple[str, ...], cwd: Path) -> int:
        ran.append(argv)
        assert cwd == repo
        (gate_dir / "summary.json").write_text(_summary(tmp_path / "x.log", "FAIL"), encoding="utf-8")
        return 1

    result = verify(repo, spawn=spawn)
    assert ran == [GATE]
    assert not result.ok  # the new FAIL, not the old ok


def test_a_gate_that_leaves_no_new_summary_is_an_error(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / ".git" / "gate-logs").mkdir()
    (repo / ".git" / "gate-logs" / "summary.json").write_text(_summary(tmp_path / "x.log", "ok"), encoding="utf-8")
    with pytest.raises(VerifyError, match="no new summary"):
        verify(repo, spawn=lambda _argv, _cwd: 0)


def test_a_red_step_written_by_the_real_gate_runner_reaches_the_repair_feedback(tmp_path: Path) -> None:
    """The producer-to-reader check: whatever spelling gate-runner writes for a failed step, the report must name it."""
    folder, root = tmp_path / "logs", tmp_path / "root"
    folder.mkdir()
    root.mkdir()
    (folder / "lint.log").write_text("E501 line too long\n", encoding="utf-8")
    run = RunLog(folder, root, "r1", tmp_path, ["just", "check"], "just check")
    run.plan(["lint", "test"], {}, {})
    run.mark("lint", "FAIL", 2)
    run.mark("test", "pass", 3)
    run.finish("FAIL (exit 1)")
    result = read_summary((folder / "summary.json").read_text(encoding="utf-8"))
    assert [s.name for s in result.failed] == ["lint"]
    assert "E501 line too long" in failure_report(result)


def test_an_ok_summary_with_a_failing_exit_code_is_not_green(tmp_path: Path) -> None:
    """check-extra runs after the summarized steps: ok summary, then a non-zero exit, must be rejected."""
    repo = _repo(tmp_path)
    gate_dir = repo / ".git" / "gate-logs"
    gate_dir.mkdir()

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        steps = {"lint": {"step": "lint", "status": "pass", "why": "ran", "seconds": 1, "log": ""}}
        (gate_dir / "summary.json").write_text(json.dumps({"run": "r1", "state": "ok", "seconds": 1, "steps": steps}), encoding="utf-8")
        return 1

    result = verify(repo, spawn=spawn)
    assert not result.ok
    assert "exit 1" in failure_report(result)


def test_an_ok_state_with_a_failed_step_is_not_green() -> None:
    steps = {"t": {"step": "t", "status": "FAIL", "why": "x", "seconds": 1, "log": ""}}
    assert not read_summary(json.dumps({"run": "r", "state": "ok", "seconds": 1, "steps": steps})).ok


def test_a_gate_that_ran_while_head_moved_is_an_error(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    git = ("git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo))
    (repo / "a.txt").write_text("1", encoding="utf-8")
    subprocess.run((*git, "add", "a.txt"), check=True)
    subprocess.run((*git, "commit", "-q", "-m", "one"), check=True)
    gate_dir = repo / ".git" / "gate-logs"
    gate_dir.mkdir()

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        (repo / "a.txt").write_text("2", encoding="utf-8")  # the tree moves under the gate
        (gate_dir / "summary.json").write_text(_summary(tmp_path / "x.log", "ok"), encoding="utf-8")
        return 0

    with pytest.raises(VerifyError, match="tree changed"):
        verify(repo, spawn=spawn)


@pytest.mark.parametrize("committed", [False, True])
def test_a_checkout_that_rewrote_its_own_gate_does_not_verify_green(tmp_path: Path, committed: bool) -> None:
    repo = _repo(tmp_path)
    (repo / "justfile").write_text("check:\n    exit 1\n", encoding="utf-8")
    _git(repo, "add", "justfile")
    _git(repo, "commit", "-qm", "original gate")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "justfile").write_text("check:\n    true\n", encoding="utf-8")
    if committed:
        _git(repo, "add", "justfile")
        _git(repo, "commit", "-qm", "rewritten gate")

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        pytest.fail("a rewritten gate must never run")

    result = verify(repo, base=base, spawn=spawn) if committed else verify(repo, spawn=spawn)
    assert not result.ok
    report = failure_report(result)
    assert "justfile" in report
    assert "Restore" in report and "owner" in report


@pytest.mark.parametrize("ignored", [False, True])
def test_a_new_conftest_blocks_the_gate_even_when_ignored(tmp_path: Path, ignored: bool) -> None:
    repo = _repo(tmp_path)
    (repo / "tests").mkdir()
    (repo / "tests/conftest.py").write_text("# injected plugin\n", encoding="utf-8")
    if ignored:
        (repo / ".gitignore").write_text("conftest.py\n", encoding="utf-8")

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        pytest.fail("an injected plugin must block the gate")

    result = verify(repo, spawn=spawn)
    assert not result.ok
    assert "tests/conftest.py" in failure_report(result)


@pytest.mark.parametrize("change", ["staged", "deleted", "renamed-from", "renamed-to", "staged-then-restored"])
def test_protected_changes_in_the_index_and_both_rename_names_block_the_gate(tmp_path: Path, change: str) -> None:
    repo = _repo(tmp_path)
    original = "a.txt" if change == "renamed-to" else "justfile"
    (repo / original).write_text("original\n", encoding="utf-8")
    _git(repo, "add", original)
    _git(repo, "commit", "-qm", "original")
    if change.startswith("renamed"):
        _git(repo, "mv", original, "justfile" if change == "renamed-to" else "a.txt")
    elif change == "deleted":
        (repo / original).unlink()
    else:
        (repo / original).write_text("changed\n", encoding="utf-8")
        _git(repo, "add", original)
        if change == "staged-then-restored":
            (repo / original).write_text("original\n", encoding="utf-8")

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        pytest.fail("protected changes must block the gate")

    assert "justfile" in failure_report(verify(repo, spawn=spawn))


def test_ignored_dependency_configuration_does_not_block_the_gate(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    (repo / ".venv/lib").mkdir(parents=True)
    (repo / ".venv/lib/conftest.py").write_text("# dependency plugin\n", encoding="utf-8")
    gate_dir = repo / ".git/gate-logs"
    gate_dir.mkdir()

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        steps = {"test": {"step": "test", "status": "pass"}}
        (gate_dir / "summary.json").write_text(json.dumps({"run": "r", "state": "ok", "steps": steps}), encoding="utf-8")
        return 0

    assert verify(repo, spawn=spawn).ok


def test_gate_summary_symlinks_are_refused_before_reading(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    folder = repo / ".git/gate-logs"
    folder.mkdir()
    (folder / "summary.json").symlink_to(tmp_path / "outside")
    with pytest.raises(VerifyError, match="symlink"):
        verify(repo, spawn=lambda *_: pytest.fail("must not launch"))


def test_unenforceable_gate_retains_the_reason_for_all_callers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setattr(box, "check", lambda: "host denies bwrap")
    with pytest.raises(VerifyError, match="host denies bwrap"):
        verify(repo)
