"""Verification reads the summary the gate leaves; it never trusts an old one or an exit code alone."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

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
