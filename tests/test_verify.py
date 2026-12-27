"""Verification reads the summary the gate leaves; it never trusts an old one or an exit code alone."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest
from gate_runner.runlog import RunLog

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
    return tmp_path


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

    def spawn(argv: tuple[str, ...], cwd: Path, _env: object) -> int:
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
        verify(repo, spawn=lambda _argv, _cwd, _env: 0)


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

    def spawn(_argv: tuple[str, ...], _cwd: Path, _env: object) -> int:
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

    def spawn(_argv: tuple[str, ...], _cwd: Path, _env: object) -> int:
        (repo / "a.txt").write_text("2", encoding="utf-8")  # the tree moves under the gate
        (gate_dir / "summary.json").write_text(_summary(tmp_path / "x.log", "ok"), encoding="utf-8")
        return 0

    with pytest.raises(VerifyError, match="tree changed"):
        verify(repo, spawn=spawn)
