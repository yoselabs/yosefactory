from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests.feature.test_runner_builder import TOOLS
from yosefactory.feature.building.boxed import BoxedChecks, BoxedPreparer
from yosefactory.feature.gitrun import git
from yosefactory.feature.model import Point
from yosefactory.feature.proof import AnyProver, BoxedProofRunner
from yosefactory.feature.record import Record

if TYPE_CHECKING:
    from yosefactory.feature.proof import Launch
    from yosefactory.repo_box import LaunchOptions


def _denied(argv: tuple[str, ...], cwd: Path) -> tuple[int, str]:
    return 126, "no repository command: bwrap is not installed"


def _repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    (repo / "f").write_text("x\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    return repo, git(repo, "rev-parse", "HEAD").stdout.strip()


def test_a_check_is_refused_not_run_when_there_is_no_box(tmp_path: Path) -> None:
    ok, output = BoxedChecks(_denied)(("just", "lint"))(tmp_path)
    assert ok is False
    assert "not run" in output


def test_a_check_reports_the_commands_own_verdict_when_boxed(tmp_path: Path) -> None:
    seen: list[tuple[str, ...]] = []

    def fine(argv: tuple[str, ...], cwd: Path) -> tuple[int, str]:
        seen.append(argv)
        return (0, "ok") if argv[-1] == "green" else (1, "red")

    assert BoxedChecks(fine)(("x", "green"))(tmp_path) == (True, "ok")
    assert BoxedChecks(fine)(("x", "red"))(tmp_path) == (False, "red")
    assert seen == [("x", "green"), ("x", "red")]


def test_slot_preparation_blames_the_environment_when_there_is_no_box(tmp_path: Path) -> None:
    check = BoxedPreparer(run=_denied, prepare_argv=("just", "bootstrap")).prepare(tmp_path)
    assert (check.ok, check.kind) == (False, "environment")
    assert BoxedPreparer(run=_denied).ready(tmp_path).ok is True


def test_a_proof_command_is_not_run_outside_the_box(tmp_path: Path) -> None:
    repo, tip = _repo(tmp_path)

    def no_box(argv: tuple[str, ...], cwd: Path, options: LaunchOptions) -> tuple[int | None, str]:
        return 126, "no repository command: bwrap is not installed"

    prover = AnyProver(repo, tmp_path / "evidence", tmp_path / "scratch", BoxedProofRunner({"PATH": TOOLS}, no_box))
    point = Point("P1", "it works", "command", ("true",))
    made = prover.capture("F-1", tip, [point])
    assert [(e.point, e.status) for e in made] == [("P1", "failed")]
    assert "exited 0" not in made[0].summary


def test_every_saying_names_who_said_it_and_only_owner_or_coordinator_are_allowed(tmp_path: Path) -> None:
    record = Record(tmp_path, "r", "F-20261231-0001")
    record.say("a badge for costly runs", by="coordinator")
    record.say("looks fine", by="owner")
    assert record.provenance() == [("source/001", "coordinator"), ("source/002", "owner")]
    with pytest.raises(ValueError, match="by must be"):
        record.say("x", by="deni")


_JUNIT = '<testsuite><testcase classname="t" name="a"/><testcase classname="t" name="b"/></testsuite>'
_PYTEST_SAYS = "tests/test_watch.py ..  [100%]\n2 passed in 0.10s\n"


def _proved(tmp_path: Path, launch: Launch) -> tuple[str, str]:
    repo, tip = _repo(tmp_path)
    prover = AnyProver(repo, tmp_path / "evidence", tmp_path / "scratch", BoxedProofRunner({"PATH": TOOLS}, launch))
    made = prover.capture("F-1", tip, [Point("A16", "watch holds", "test", ("pytest", "tests/test_watch.py"))])
    return made[0].status, made[0].summary


def test_a_passing_test_proof_is_not_failed_by_what_the_test_runner_prints(tmp_path: Path) -> None:
    def launch(argv: tuple[str, ...], cwd: Path, options: LaunchOptions) -> tuple[int | None, str]:
        (Path((options.env or {})["EVIDENCE_REPORTS"]) / "junit.xml").write_text(_JUNIT, encoding="utf-8")
        return 0, _PYTEST_SAYS

    status, summary = _proved(tmp_path, launch)
    assert status == "proven"
    assert summary.startswith("2 passed, 0 failed, 0 skipped")
    assert "ran: pytest tests/test_watch.py" in summary


def test_the_proof_run_asks_pytest_for_a_junit_report_in_the_reports_folder(tmp_path: Path) -> None:
    def launch(argv: tuple[str, ...], cwd: Path, options: LaunchOptions) -> tuple[int | None, str]:
        asked = re.search(r"--junitxml=(\S+)", (options.env or {}).get("PYTEST_ADDOPTS", ""))
        if asked is not None:
            Path(asked.group(1)).write_text(_JUNIT, encoding="utf-8")
        return 0, _PYTEST_SAYS

    assert _proved(tmp_path, launch)[0] == "proven"


def test_a_command_that_already_sends_its_report_to_stderr_and_names_its_junit_still_works(tmp_path: Path) -> None:
    def launch(argv: tuple[str, ...], cwd: Path, options: LaunchOptions) -> tuple[int | None, str]:
        env = options.env or {}
        assert env["PYTEST_ADDOPTS"].count("--junitxml=") == 1
        (Path(env["EVIDENCE_REPORTS"]) / "junit.xml").write_text(_JUNIT, encoding="utf-8")
        return 0, ""

    repo, tip = _repo(tmp_path)
    prover = AnyProver(repo, tmp_path / "evidence", tmp_path / "scratch", BoxedProofRunner({"PATH": TOOLS}, launch))
    wrapped = ("sh", "-c", 'uv run --locked pytest -q --junitxml="$EVIDENCE_REPORTS/junit.xml" tests/test_watch.py 1>&2')
    assert prover.capture("F-1", tip, [Point("A16", "watch holds", "test", wrapped)])[0].status == "proven"
