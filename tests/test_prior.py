from __future__ import annotations

import json
from pathlib import Path

import pytest
from any_workflow import Node, compile_plan, load

from yosefactory import prior
from yosefactory.fakes import World, make_world
from yosefactory.place import Place
from yosefactory.prior import ALREADY, findings, settle
from yosefactory.runner import Context
from yosefactory.verify import GateResult, StepResult, VerifyError, VerifyOptions

SETUP = """
import pathlib
pathlib.Path("tests/test_add.py").write_text("from calc import add\\n\\n\\ndef test_add_sums():\\n    assert add(2, 3) == 5\\n")
pathlib.Path("calc.py").write_text("def add(a, b):\\n    return a + b\\n\\n\\ndef double(a):\\n    return a * 2\\n")
pathlib.Path(".yose/pr.md").write_text("# Make add return the sum\\n\\n## Cause\\ncalc.py:2 subtracts\\n\\n## Proof\\npytest: 1 passed\\n")
"""
GOOD = SETUP
OLD = "def test_old():\n    assert 1 == 2\n"


@pytest.fixture
def world(tmp_path: Path) -> World:
    return make_world(tmp_path, Path(__file__).resolve().parent.parent / "workflows")


def _red(tmp_path: Path, logs: dict[str, str]) -> GateResult:
    steps = []
    for name, text in logs.items():
        (tmp_path / f"{name}.log").write_text(text, encoding="utf-8")
        steps.append(StepResult(name, "FAIL", "exit 1", 1.0, str(tmp_path / f"{name}.log")))
    return GateResult("r", "failed", 1.0, tuple(steps), exit_code=1)


def test_a_log_that_names_tests_is_read_as_its_failing_tests_else_as_its_lines(tmp_path: Path) -> None:
    log = "....F\nFAILED tests/test_a.py::test_one - assert 1 == 2\nERROR tests/test_b.py - ImportError\n1 failed, 4 passed in 0.31s\n"
    assert findings(log, tmp_path) == {"tests/test_a.py::test_one", "tests/test_b.py"}
    assert findings(f"{tmp_path}/a.py:3: E501 line too long\nfound 1 error in 12ms\n", tmp_path) == {
        "./a.py:3: E501 line too long",
        "found 1 error in",
    }


def test_failures_the_base_already_has_end_the_node_for_good_with_the_list(tmp_path: Path) -> None:
    red = _red(tmp_path, {"test": "FAILED tests/test_old.py::test_old - assert\n2 failed in 1s\n", "dep-audit": "glob 10.5.0: 1 known\n"})
    base = {
        "test": frozenset({"tests/test_old.py::test_old", "tests/test_other.py::test_x"}),
        "dep-audit": frozenset({"glob 10.5.0: 1 known"}),
    }
    outcome = settle(red, tmp_path, base, "a" * 40)
    assert (outcome.ok, outcome.final) == (False, True)
    assert outcome.output.startswith(f"{ALREADY} (base commit aaaaaaaaaaaa)")
    assert "- test: tests/test_old.py::test_old" in outcome.output
    assert "- dep-audit: glob 10.5.0: 1 known" in outcome.output


def test_one_failure_of_the_runs_own_sends_the_agent_back_and_names_what_is_not_its_to_fix(tmp_path: Path) -> None:
    red = _red(
        tmp_path,
        {"test": "FAILED tests/test_old.py::test_old\nFAILED tests/test_new.py::test_new\n", "dep-audit": "glob 10.5.0: 1 known\n"},
    )
    base = {"test": frozenset({"tests/test_old.py::test_old"}), "dep-audit": frozenset({"glob 10.5.0: 1 known"})}
    outcome = settle(red, tmp_path, base)
    assert (outcome.ok, outcome.final) == (False, False)
    assert outcome.output.startswith("## gate: failed")
    assert "already failing on the untouched base commit, not yours to fix:\n- dep-audit: glob 10.5.0: 1 known" in outcome.output
    assert "- test:" not in outcome.output


def test_what_cannot_be_told_is_never_read_as_already_failing(tmp_path: Path) -> None:
    red = _red(tmp_path, {"test": "FAILED tests/test_old.py::test_old\n"})
    assert not settle(red, tmp_path, None).final
    assert not settle(red, tmp_path, {}).final
    assert not settle(red, tmp_path, {"test": None}).final
    assert not settle(red, tmp_path, {"lint": frozenset({"x"})}).final
    gone = GateResult("r", "failed", 1.0, (StepResult("test", "FAIL", "exit 1", 1.0, str(tmp_path / "none.log")),), exit_code=1)
    assert not settle(gone, tmp_path, {"test": frozenset({"x"})}).final
    unjudged = GateResult("r", "failed", 1.0, (*red.steps, StepResult("lint", "running", "", 0.0, "")), exit_code=1)
    assert not settle(unjudged, tmp_path, {"test": frozenset({"tests/test_old.py::test_old"})}).final


def _break_base(world: World) -> None:
    (world.repo / "tests" / "test_old.py").write_text(OLD, encoding="utf-8")
    world.git(world.repo, "add", "-A")
    world.git(world.repo, "commit", "-q", "-m", "a test that was red before any run")
    world.git(world.repo, "push", "-q", "origin", "main")


def test_a_run_on_a_repository_that_was_already_red_stops_after_one_attempt_and_publishes_nothing(world: World) -> None:
    _break_base(world)
    result = world.run("direct", GOOD)
    assert (result["state"], result["failed_node"]) == ("failed", "checks")
    assert [name for name, _, _ in result["ran"]].count("implement") == 1
    assert str(result["failure"]).startswith(ALREADY)
    assert "- tests: tests/test_old.py::test_old" in str(result["failure"])
    events = (world.repo / ".yose" / "events" / "run-1.jsonl").read_text(encoding="utf-8")
    said = next(json.loads(line) for line in events.splitlines() if ALREADY in line)
    assert (said["type"], said["node"], said["ok"]) == ("tool", "checks", False)
    assert not world.git(world.origin, "branch", "--list", "yose/run-1").strip()
    assert not world.pr_body()


def test_a_run_that_adds_a_failure_of_its_own_to_a_red_repository_is_sent_back(world: World) -> None:
    _break_base(world)
    worse = SETUP + "pathlib.Path('tests/test_mine.py').write_text('def test_mine():\\n    assert 0\\n')\n"
    result = world.run("direct", worse)
    assert [name for name, _, _ in result["ran"]].count("implement") > 1
    assert result["state"] != "done"
    assert not world.git(world.origin, "branch", "--list", "yose/run-1").strip()


def test_the_base_gate_uses_the_requested_commit_and_a_blocked_install_is_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(*args: object, **kwargs: object) -> tuple[int, str]:
        return 0, ""

    def install(*args: object) -> tuple[str, ...]:
        return ()

    monkeypatch.setattr(prior.proc, "run", run)
    monkeypatch.setattr(prior, "install_command", install)
    commit = "a" * 40

    def verify(repo: Path, options: VerifyOptions) -> GateResult:
        assert options.base == commit
        return GateResult("", "blocked", 0, (), output="protected paths changed during install")

    monkeypatch.setattr(prior, "verify", verify)
    assert prior.base_findings(tmp_path, commit, Place(), None) is None


def test_prior_uses_the_runners_base_instead_of_a_checks_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    node = (
        compile_plan(
            load("""schema: factory.workflow/2
name: w
version: 1
nodes:
  - id: gate
    kind: gate
    exec: shell
    argv: [just, check]
""")
        )
        .steps[0]
        .node
    )
    commit = "a" * 40
    red = _red(tmp_path, {"test": "FAILED tests/test_old.py::test_old"})

    def verify(repo: Path, options: VerifyOptions) -> GateResult:
        assert options.base == commit
        return red

    def base_of(slot: Path, base: str, place: Place, timeout: float | None) -> prior.Base:
        assert base == commit
        return {"test": frozenset({"tests/test_old.py::test_old"})}

    monkeypatch.setattr(prior, "verify", verify)
    ctx = Context("t", tmp_path, {}, "", 1, "r", base=commit, receipts={"base": "b" * 40})
    outcome = prior.gate(node, ctx, base_of=base_of)
    assert not outcome.ok
    assert outcome.final
    assert ALREADY in outcome.output


def test_base_install_enforcement_failure_keeps_its_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def git(*args: object, **kwargs: object) -> tuple[int, str]:
        return 0, ""

    def install(*args: object, **kwargs: object) -> tuple[str, ...]:
        return "sh", "install.sh"

    def denied(*args: object, **kwargs: object) -> tuple[int, str]:
        return 126, "host denies bwrap"

    monkeypatch.setattr(prior.proc, "run", git)
    monkeypatch.setattr(prior, "install_command", install)
    monkeypatch.setattr(prior.repo_box, "run", denied)
    with pytest.raises(prior.VerifyError, match="host denies bwrap"):
        prior.base_findings(tmp_path, "a" * 40, Place(), 30)


def _gate_node() -> Node:
    return (
        compile_plan(
            load("""schema: factory.workflow/2
name: w
version: 1
nodes:
  - id: gate
    kind: gate
    exec: shell
    argv: [just, check]
""")
        )
        .steps[0]
        .node
    )


def test_a_gate_stopped_at_its_time_limit_ends_the_node_for_good_and_names_its_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def verify(repo: Path, options: VerifyOptions) -> GateResult:
        msg = "the gate ran past its 3000s limit and was stopped; its logs so far are in /logs"
        raise VerifyError(msg, "tail", timed_out=True)

    monkeypatch.setattr(prior, "verify", verify)
    outcome = prior.gate(_gate_node(), Context("t", tmp_path, {}, "", 1, "r"))
    assert (outcome.ok, outcome.final) == (False, True)
    assert outcome.output.startswith("## gate timed out: the gate ran past its 3000s limit")
    assert "/logs" in outcome.output


def test_a_gate_with_no_result_for_another_reason_is_still_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def verify(repo: Path, options: VerifyOptions) -> GateResult:
        msg = "the gate left no new summary"
        raise VerifyError(msg, "tail")

    monkeypatch.setattr(prior, "verify", verify)
    outcome = prior.gate(_gate_node(), Context("t", tmp_path, {}, "", 1, "r"))
    assert (outcome.ok, outcome.final) == (False, False)
    assert outcome.output.startswith("## gate: the gate left no new summary")
