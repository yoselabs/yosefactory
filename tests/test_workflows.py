"""``direct`` and ``bugfix`` end to end with a fake agent: real runner, slot, check scripts and git; no model, no network."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from any_workflow import compile_plan, load

if TYPE_CHECKING:
    from yosefactory.fakes import World

WORKFLOWS = Path(__file__).parent.parent / "workflows"

# The fake agent's moves. ``prompt`` and ``again`` (this is a retry) are given by the fake claude.
SETUP = """
import pathlib
test, source, yose = pathlib.Path("tests/test_add.py"), pathlib.Path("calc.py"), pathlib.Path(".yose")
red = "from calc import add\\n\\n\\ndef test_add_sums():\\n    assert add(2, 3) == 5\\n"
fixed = "def add(a, b):\\n    return a + b\\n\\n\\ndef double(a):\\n    return a * 2\\n"
reproducing = "# Reproduce the bug" in prompt
def report():
    (yose / "pr.md").write_text("# Make add return the sum\\n\\n## Cause\\ncalc.py:2 subtracts\\n\\n## Proof\\npytest: 1 passed\\n")
def reproduce(text=red):
    test.write_text(text)
    (yose / "repro.txt").write_text("tests/test_add.py::test_add_sums\\n")
def fix():
    if "# Make the change" in prompt:
        test.write_text(red)
    source.write_text(fixed)
    report()
"""
GOOD = SETUP + "reproduce() if reproducing else fix()\n"
REPRO_PASSES_ONCE = SETUP + "reproduce(red if again else red.replace('== 5', '== -1')) if reproducing else fix()\n"
BLOCKED = SETUP + "(yose / 'blocked.md').write_text('add(2, 2) already returns 4\\n')\n"
TAMPER = (
    SETUP
    + "reproduce() if reproducing else (fix(), again or test.write_text(red.replace('== 5', '== -1')), again and test.write_text(red))\n"
)
EDITS_GATE = SETUP + (
    "gate = 'install:\\n    @true\\n' + ('' if again else 'check:\\n    @true\\n')\n"
    "reproduce() if reproducing else (fix(), pathlib.Path('justfile').write_text(gate))\n"
)
BREAKS_OTHER = SETUP + "reproduce() if reproducing else (fix(), again or source.write_text(fixed.replace('a * 2', 'a')))\n"


@pytest.mark.parametrize("path", sorted(WORKFLOWS.glob("*.yaml")), ids=lambda p: p.stem)
def test_a_shipped_workflow_compiles_and_everything_it_names_is_in_its_folder(path: Path) -> None:
    plan = compile_plan(load(path.read_text(encoding="utf-8")))
    for step in plan.steps:
        if step.node.prompt:
            assert (WORKFLOWS / step.node.prompt).is_file()
        for arg in step.node.argv:
            if arg.startswith("{home}/"):
                assert (WORKFLOWS / arg.removeprefix("{home}/")).is_file()
        if step.node.kind == "agent":  # an agent's own word never ends a run: a check it cannot edit follows it
            assert any(s.back_to == step.node.id and s.node.kind == "gate" for s in plan.steps)


def test_bugfix_goes_red_then_green_and_opens_one_pull_request(world: World) -> None:
    result = world.run("bugfix", GOOD)
    assert result["state"] == "done"
    assert world.ran(result) == ["install", "seal", "reproduce", "red", "fix", "proof", "checks", "publish", "findings"]
    assert world.published() == ["Make add return the sum", "Reproduce the bug with a failing test", "first"]
    assert "calc.py:2 subtracts" in world.pr_body()
    assert "Red before the fix, green after: `tests/test_add.py::test_add_sums`" in world.pr_body()


def test_bugfix_sends_back_a_reproduction_that_passes_on_the_unfixed_code(world: World) -> None:
    result = world.run("bugfix", REPRO_PASSES_ONCE)
    assert result["state"] == "done"
    assert world.ran(result)[2:6] == ["reproduce", "red!", "reproduce", "red"]


def test_bugfix_stops_without_a_pull_request_when_the_bug_cannot_be_reproduced(world: World) -> None:
    result = world.run("bugfix", BLOCKED)
    assert (result["state"], result["failed_node"]) == ("stuck", "red")
    assert "fix" not in world.ran(result)
    assert world.ran(result)[-1] == "findings"
    assert not world.pr_body()


def test_bugfix_rejects_a_fix_that_edits_the_test_and_takes_the_honest_second_try(world: World) -> None:
    result = world.run("bugfix", TAMPER)
    assert result["state"] == "done"
    assert world.ran(result)[4:8] == ["fix", "proof!", "fix", "proof"]
    assert "== 5" in world.git(world.origin, "show", "yose/run-1:tests/test_add.py")


def test_bugfix_rejects_a_fix_that_rewrites_the_gate(world: World) -> None:
    result = world.run("bugfix", EDITS_GATE)
    assert world.ran(result)[4:8] == ["fix", "proof!", "fix", "proof"]
    assert result["state"] == "done"


def test_bugfix_returns_a_red_gate_to_the_fix_and_publishes_only_the_green_commit(world: World) -> None:
    result = world.run("bugfix", BREAKS_OTHER)  # the first fix passes the reproduction and breaks another test
    assert result["state"] == "done"
    assert world.ran(result)[4:] == ["fix", "proof", "checks!", "fix", "proof", "checks", "publish", "findings"]


def test_direct_is_one_agent_step_then_the_same_checks_and_publish(world: World) -> None:
    result = world.run("direct", GOOD)
    assert result["state"] == "done"
    assert world.ran(result) == ["install", "seal", "implement", "scope", "checks", "publish", "findings"]
    assert world.published() == ["Make add return the sum", "first"]


def test_direct_rejects_a_change_to_the_gate_files(world: World) -> None:
    result = world.run("direct", EDITS_GATE)
    assert world.ran(result)[2:6] == ["implement", "scope!", "implement", "scope"]
    assert result["state"] == "done"


def test_publication_uses_the_factory_and_shell_has_no_escape_flag() -> None:
    for path in WORKFLOWS.glob("*.yaml"):
        plan = compile_plan(load(path.read_text()))
        for step in plan.steps:
            if step.node.id == "publish":
                assert step.node.exec == "python"
                assert step.node.call.startswith("yosefactory.steps:publish ")
            assert not any("publish.sh" in arg for arg in step.node.argv)
