from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, override

import pytest
from any_ticket_loop import Failed
from any_tracker import Held

from tests.feature.test_restart import Builder, Integrator
from yosefactory.feature import binding
from yosefactory.feature import spec as spec_mod
from yosefactory.feature.binding import Guard
from yosefactory.feature.building.runner import FeatureRunner
from yosefactory.feature.gitrun import git
from yosefactory.feature.model import Intent, Point, Spec, TaskPlan
from yosefactory.feature.ports import Item, Run
from yosefactory.feature.proof import AnyProver, BoxedProofRunner
from yosefactory.feature.subtask_item import published_item

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from yosefactory.repo_box import LaunchOptions

PASS = '<testsuite><testcase classname="t" name="a"/></testsuite>'
SKIP = '<testsuite><testcase classname="t" name="a"><skipped/></testcase></testsuite>'
BASE = ("uv", "run", "--locked", "pytest", "-q")


def _repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    for name, body in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(body, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c")
    return repo, git(repo, "rev-parse", "HEAD").stdout.strip()


def _bind(point: str, *ids: str) -> dict[str, str]:
    return {f".yose/proof/{point}.json": json.dumps({"tests": list(ids)})}


SPEC = Spec(1, "t", (), (), (Point("A1", "it works", "test"), Point("A2", "looks right", "screenshot", ("shot",))))
ITEM = Item("F/T1", "t", "A1: it works", "body", ("serves:A1",), ())


@dataclass
class Noting(Builder):
    notes: list[str] = field(default_factory=list)

    @override
    def start(self, task: Item, _base: str, notes: Sequence[str], /) -> Run:
        self.notes.extend(notes)
        return super().start(task, _base, notes)


@dataclass
class Box:
    junit: str = PASS
    code: int = 0
    seen: list[tuple[str, ...]] = field(default_factory=list)

    def __call__(self, argv: tuple[str, ...], cwd: Path) -> tuple[int, str]:
        self.seen.append(argv)
        asked = next((a.split("=", 1)[1] for a in argv if a.startswith("--junitxml=")), "")
        if asked:
            Path(asked).parent.mkdir(parents=True, exist_ok=True)
            Path(asked).write_text(self.junit, encoding="utf-8")
        return self.code, "output\n"


def _guard(tmp_path: Path, repo: Path, box: Box) -> Guard:
    return Guard(repo, tmp_path / "scratch", lambda: SPEC, box, BASE)


@pytest.mark.parametrize(
    ("given", "why"),
    [
        ("tests/missing.py::test_x", "no such file"),
        ("../outside.py::test_x", "inside the repository"),
        ("/etc/passwd", "inside the repository"),
        ("--collect-only", "an option"),
        ("tests/test_a.py::test_x\nrm", "one line"),
        ("", "empty"),
    ],
)
def test_only_ids_of_existing_test_files_inside_the_repository_are_accepted(tmp_path: Path, given: str, why: str) -> None:
    repo, tip = _repo(tmp_path, {"tests/test_a.py": "x = 1\n"})
    assert why in binding.refuse(repo, tip, (given,))


def test_an_id_of_an_existing_test_with_brackets_and_spaces_is_accepted(tmp_path: Path) -> None:
    repo, tip = _repo(tmp_path, {"tests/test_a.py": "x = 1\n"})
    assert binding.refuse(repo, tip, ("tests/test_a.py::test_x[0.1-a b]", "tests/test_a.py")) == ""


def test_the_command_is_built_by_the_factory_with_each_id_as_its_own_argument() -> None:
    assert binding.command(BASE, ("tests/a.py::x", "tests/b.py")) == (*BASE, "tests/a.py::x", "tests/b.py")


def test_a_binding_file_may_hold_only_test_ids(tmp_path: Path) -> None:
    repo, tip = _repo(
        tmp_path, {"tests/test_a.py": "x\n", ".yose/proof/A1.json": json.dumps({"tests": ["tests/test_a.py"], "command": ["rm"]})}
    )
    found, problems = binding.read(repo, tip)
    assert found == {}
    assert "only `tests`" in problems["A1"]


def test_a_test_point_with_no_named_tests_sends_the_subtask_back_saying_how(tmp_path: Path) -> None:
    repo, tip = _repo(tmp_path, {"tests/test_a.py": "x\n"})
    said = _guard(tmp_path, repo, Box())(ITEM, tip)
    assert "A1" in said
    assert ".yose/proof/A1.json" in said


def test_named_tests_that_ran_and_passed_let_the_subtask_through(tmp_path: Path) -> None:
    repo, tip = _repo(tmp_path, {"tests/test_a.py": "x\n", **_bind("A1", "tests/test_a.py::test_x")})
    box = Box()
    assert _guard(tmp_path, repo, box)(ITEM, tip) == ""
    assert box.seen[0][: len(BASE)] == BASE
    assert "tests/test_a.py::test_x" in box.seen[0]


def test_skipped_tests_do_not_count_as_proof(tmp_path: Path) -> None:
    repo, tip = _repo(tmp_path, {"tests/test_a.py": "x\n", **_bind("A1", "tests/test_a.py::test_x")})
    assert "no passing test" in _guard(tmp_path, repo, Box(junit=SKIP))(ITEM, tip)


def test_a_later_subtask_that_renames_an_earlier_point_test_is_caught_by_its_own_guard(tmp_path: Path) -> None:
    repo, tip = _repo(tmp_path, {"tests/test_renamed.py": "x\n", **_bind("A1", "tests/test_old.py::test_x")})
    later = Item("F/T2", "t", "A2: looks right", "body", ("serves:A2",), ())
    said = _guard(tmp_path, repo, Box())(later, tip)
    assert "A1" in said
    assert "no such file" in said


def test_points_that_are_not_tests_keep_the_specs_own_command(tmp_path: Path) -> None:
    repo, tip = _repo(tmp_path, {"tests/test_a.py": "x\n", **_bind("A2", "tests/test_a.py")})
    later = Item("F/T2", "t", "A2: looks right", "body", ("serves:A2",), ())
    assert _guard(tmp_path, repo, Box())(later, tip) == ""


def test_a_guard_failure_keeps_the_subtask_from_merging_and_reaches_the_next_attempt(tmp_path: Path) -> None:
    submitted: list[str] = []

    class Land(Integrator):
        @override
        def submit(self, feature: str, task: str, head: str, started_from: str, ref: str, /) -> None:
            submitted.append(task)

    builder = Noting([Run("F/T1", 1, "built", head="abc", run_id="F-T1-1")])
    runner = FeatureRunner(tmp_path / "runner.json", "F", builder, Land(), lambda: [ITEM])
    runner.guard = lambda item, head, started_from: "A1: name your tests"
    runner.repo = tmp_path
    (tmp_path / "runner.json").write_text(json.dumps({"loop-run": {"task": "F/T1", "n": 1}}))
    outcome = runner.poll("loop-run")
    assert isinstance(outcome, Failed)
    assert "A1: name your tests" in outcome.reason
    assert submitted == []
    runner.launch(Held("1", "F/T1", "fp", closed=False), "loop-run-2", resume=False)
    assert any("A1: name your tests" in note for note in builder.notes)


def test_the_proof_step_runs_the_named_tests_with_the_factorys_command(tmp_path: Path) -> None:
    repo, tip = _repo(tmp_path, {"tests/test_a.py": "x\n", **_bind("A1", "tests/test_a.py::test_x")})
    seen: list[tuple[str, ...]] = []

    def launch(argv: tuple[str, ...], cwd: Path, options: LaunchOptions) -> tuple[int | None, str]:
        seen.append(argv)
        reports = (options.env or {})["EVIDENCE_REPORTS"]
        (Path(reports) / "junit.xml").write_text(PASS, encoding="utf-8")
        return 0, ""

    prover = AnyProver(repo, tmp_path / "evidence", tmp_path / "scratch", BoxedProofRunner({"PATH": "/usr/bin"}, launch))
    prover.test_command = BASE
    made = prover.capture("F-1", tip, SPEC.points)
    assert [(e.point, e.status) for e in made if e.point == "A1"] == [("A1", "proven")]
    assert seen[0][-len(BASE) - 1 :] == (*BASE, "tests/test_a.py::test_x")


def test_a_test_point_needs_no_command_in_the_spec_any_more_but_a_command_point_still_does() -> None:
    base = (Intent("I1", "quote"),)
    ok = spec_mod.gate(Spec(1, "t", base, (), (Point("A1", "x", "test"),)), ["quote"])
    bad = spec_mod.gate(Spec(1, "t", base, (), (Point("A1", "x", "command"),)), ["quote"])
    assert ok == []
    assert bad == ["A1: proof command names no command"]


def test_the_subtask_brief_tells_the_agent_which_proof_files_to_write_and_leaves_other_points_alone() -> None:
    plan = TaskPlan("T1", "t", "s", ("A1", "A2"), (), (), "build it")
    brief = published_item(SPEC, plan).body
    assert brief.startswith("build it")
    assert ".yose/proof/A1.json" in brief
    assert ".yose/proof/A2.json" not in brief


def _two_commits(tmp_path: Path, first: dict[str, str], then: Callable[[Path], None]) -> tuple[Path, str, str]:
    repo, before = _repo(tmp_path, first)
    then(repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "later")
    return repo, before, git(repo, "rev-parse", "HEAD").stdout.strip()


LATER = Item("F/T2", "t", "A2: looks right", "body", ("serves:A2",), ())
FILES = {"tests/test_a.py": "x\n", "tests/test_b.py": "x\n", **_bind("A1", "tests/test_a.py::test_x")}


def _delete_a1(r: Path) -> None:
    (r / ".yose/proof/A1.json").unlink()


def test_a_later_subtask_that_deletes_another_points_named_tests_is_refused(tmp_path: Path) -> None:
    repo, before, head = _two_commits(tmp_path, FILES, _delete_a1)
    said = _guard(tmp_path, repo, Box())(LATER, head, before)
    assert "A1" in said
    assert "removed" in said


def test_a_later_subtask_that_replaces_another_points_named_tests_is_refused(tmp_path: Path) -> None:
    def swap(r: Path) -> None:
        (r / ".yose/proof/A1.json").write_text(json.dumps({"tests": ["tests/test_b.py"]}), encoding="utf-8")

    repo, before, head = _two_commits(tmp_path, FILES, swap)
    said = _guard(tmp_path, repo, Box())(LATER, head, before)
    assert "A1" in said
    assert "changed" in said


def test_the_subtask_that_serves_a_point_may_replace_its_own_list(tmp_path: Path) -> None:
    def swap(r: Path) -> None:
        (r / ".yose/proof/A1.json").write_text(json.dumps({"tests": ["tests/test_b.py"]}), encoding="utf-8")

    repo, before, head = _two_commits(tmp_path, FILES, swap)
    assert _guard(tmp_path, repo, Box())(ITEM, head, before) == ""


def test_a_served_point_with_no_list_is_let_through_only_when_the_specs_own_command_runs_and_passes(tmp_path: Path) -> None:
    spec = Spec(1, "t", (), (), (Point("A1", "it works", "test", ("uv", "run", "pytest", "tests/test_a.py")),))
    repo, tip = _repo(tmp_path, {"tests/test_a.py": "x\n"})
    ok = Guard(repo, tmp_path / "s1", lambda: spec, Box(), BASE)
    assert ok(ITEM, tip) == ""
    skipped = Guard(repo, tmp_path / "s2", lambda: spec, Box(junit=SKIP), BASE)
    assert ".yose/proof/A1.json" in skipped(ITEM, tip)
    unrunnable = Spec(1, "t", (), (), (Point("A1", "it works", "test", ("sh", "-c", "true")),))
    assert ".yose/proof/A1.json" in Guard(repo, tmp_path / "s3", lambda: unrunnable, Box(), BASE)(ITEM, tip)
