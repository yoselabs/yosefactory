"""Branches, named steps, the owner's question and the workflow version: unit checks, then the real runner with the fake agent."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from any_workflow import compile_plan, load

from yosefactory import flow
from yosefactory.place import Place, PlaceError, parse
from yosefactory.runner import Context, Outcome
from yosefactory.steps import STEPS, install_command, named, preflight

if TYPE_CHECKING:
    from yosefactory.fakes import World

WORKFLOWS = Path(__file__).parent.parent / "workflows"
HEAD = "schema: factory.workflow/2\nname: w\nversion: 3\nnodes:\n"
BRANCHES = (
    HEAD
    + """\
  - {id: route, kind: tool, exec: shell, argv: [bash, "{home}/checks/route.sh"]}
  - {id: left, kind: agent, prompt: prompts/left.md, depends_on: [route], when: route == left}
  - {id: after_left, kind: tool, exec: shell, argv: [echo, x], depends_on: [left]}
  - {id: right, kind: agent, prompt: prompts/right.md, depends_on: [route], when: "route != left"}
  - {id: join, kind: tool, exec: shell, argv: [echo, x], depends_on: [after_left, right]}
  - {id: last, kind: tool, exec: shell, argv: [echo, x], depends_on: [after_left], final: true}
"""
)
ASKING = (
    HEAD
    + """\
  - {id: question, kind: tool, exec: shell, argv: [printf, 'Publish this change?\\nOPTIONS: Approve | Reject\\n']}
  - {id: approve, kind: ask, depends_on: [question]}
  - {id: go, kind: tool, exec: shell, argv: [echo, went], depends_on: [approve], when: approve == Approve}
  - {id: stay, kind: tool, exec: shell, argv: [echo, stayed], depends_on: [approve], when: approve != Approve}
"""
)
# The fake agent: a failing test when asked to reproduce, else the fix (with the test, when there is no reproduce step) and a report.
AGENT = """
import pathlib
test, yose = pathlib.Path("tests/test_add.py"), pathlib.Path(".yose")
red = "from calc import add\\n\\n\\ndef test_add_sums():\\n    assert add(2, 3) == 5\\n"
if "# Reproduce the bug" in prompt:
    test.write_text(red)
    (yose / "repro.txt").write_text("tests/test_add.py::test_add_sums\\n")
else:
    test.write_text(red)
    pathlib.Path("calc.py").write_text("def add(a, b):\\n    return a + b\\n\\n\\ndef double(a):\\n    return a * 2\\n")
    (yose / "pr.md").write_text("# Make add return the sum\\n\\n## Cause\\ncalc.py:2 subtracts\\n\\n## Proof\\npytest: 1 passed\\n")
"""


def _taken(outputs: dict[str, str]) -> list[str]:
    """Which nodes of BRANCHES run, given the outputs so far, walking the plan the way the runner does."""
    skipped: list[str] = []
    ran: list[str] = []
    for step in compile_plan(load(BRANCHES)).steps:
        if flow.skips(step.node, outputs, skipped):
            skipped.append(step.node.id)
        else:
            ran.append(step.node.id)
            outputs.setdefault(step.node.id, "x")
    return ran


def test_the_result_of_a_step_is_its_last_line_that_is_not_blank() -> None:
    assert flow.result_of("noise\n  left \n\n") == "left"
    assert not flow.result_of("\n")


def test_a_branch_skips_the_other_path_and_the_steps_after_it_and_the_paths_join_again() -> None:
    assert _taken({"route": "log line\nleft\n"}) == ["route", "left", "after_left", "join", "last"]
    assert _taken({"route": "right"}) == ["route", "right", "join", "last"]  # a final step runs though all it depends on was skipped


@pytest.mark.parametrize("when", ["route.ok", "route == ", "nowhere == x", "join == x"])
def test_a_condition_that_cannot_be_decided_is_refused_before_a_run_starts(when: str) -> None:
    text = BRANCHES.replace("when: route == left", f"when: '{when}'")
    with pytest.raises(ValueError, match="node left: when"):
        flow.check(compile_plan(load(text)))


def test_the_version_changes_with_a_prompt_or_any_script_in_a_folder_the_workflow_uses_and_with_nothing_else(tmp_path: Path) -> None:
    for name in ("prompts/left.md", "prompts/right.md", "prompts/unused.md", "checks/route.sh", "checks/lib.sh", "notes.md"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("one\n", encoding="utf-8")
    plan = compile_plan(load(BRANCHES))

    def version() -> str:
        return flow.version_id(flow.pinned(plan, tmp_path))

    first = version()
    assert first.startswith("w@3+")
    assert first != flow.version_id(plan)  # the file alone is not the version
    for name in ("prompts/unused.md", "notes.md"):
        (tmp_path / name).write_text("two\n", encoding="utf-8")
        assert version() == first, name
    seen = {first}
    for name in ("prompts/left.md", "checks/route.sh", "checks/lib.sh"):  # lib.sh is named nowhere: route.sh may source it
        (tmp_path / name).write_text("two\n", encoding="utf-8")
        seen.add(version())
    (tmp_path / "prompts" / "right.md").unlink()
    seen.add(version())
    assert len(seen) == 5


def test_every_shipped_workflow_has_its_own_version_id() -> None:
    files = sorted(WORKFLOWS.glob("*.yaml"))
    ids = {flow.version_id(flow.pinned(compile_plan(load(f.read_text(encoding="utf-8"))), WORKFLOWS)) for f in files}
    assert len(ids) == len(files)


def test_a_workflow_can_only_call_the_factory_steps_by_name(tmp_path: Path) -> None:
    def call(name: str, task: str = "") -> Outcome:
        node = load(HEAD + f"  - {{id: n, kind: tool, exec: python, call: '{name}'}}\n").nodes[0]
        return named(node, Context(task, tmp_path, {}, "", 1, "r"))

    assert sorted(STEPS) == ["changed", "gate", "install", "publish", "review", "task_type"]
    assert call("yosefactory.steps:task_type", "Fix it\nType: Bug\n").output == "bug"
    assert call("yosefactory.steps:task_type", "a prototype: bug hunting").output == "unknown"
    refused = call("os:system")
    assert not refused.ok
    assert "not a factory step" in refused.output


def test_auto_takes_a_bug_the_bugfix_way_and_anything_else_the_direct_way(world: World) -> None:
    bug = world.run("auto", AGENT, task="add(2, 3) returns -1\ntype: bug")
    assert bug["state"] == "done", bug
    assert world.ran(bug) == ["install", "seal", "type", "reproduce", "red", "fix", "proof", "checks_fix", "publish", "findings"]
    assert bug["skipped"] == ["implement", "scope", "checks_change"]
    assert str(bug["workflow"]).startswith("auto@1+")
    change = world.run("auto", AGENT, task="add(2, 3) returns -1\ntype: chore", run_id="run-2")
    assert change["state"] == "done", change
    assert world.ran(change) == ["install", "seal", "type", "implement", "scope", "checks_change", "publish", "findings"]
    assert change["skipped"] == ["reproduce", "red", "fix", "proof", "checks_fix"]


def test_an_ask_step_waits_for_the_owner_and_the_answer_picks_the_branch(world: World, tmp_path: Path) -> None:
    home = tmp_path / "flows"
    home.mkdir()
    (home / "asking.yaml").write_text(ASKING, encoding="utf-8")
    asking = replace(world, workflows=home)
    first = asking.run("asking", "")
    assert (first["state"], first["failed_node"]) == ("waiting", "approve")
    events = [json.loads(line) for line in (world.repo / ".yose" / "events" / "run-1.jsonl").read_text(encoding="utf-8").splitlines()]
    asked = next(e for e in events if e["type"] == "question")
    assert (asked["text"], asked["options"]) == ("Publish this change?", ["Approve", "Reject"])
    assert asking.run("asking", "")["state"] == "waiting"  # still no answer: nothing ran, nothing was spent
    intent = {"id": "i1", "at": 1.0, "run": "run-1", "kind": "answer", "question": asked["id"], "value": "Approve"}
    with (world.repo / ".yose" / "intents.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(intent) + "\n")
    second = asking.run("asking", "")
    assert second["state"] == "done", second
    assert world.ran(second) == ["approve", "go"]
    assert second["skipped"] == ["stay"]
    assert second["outputs"]["approve"] == "Approve"  # pyrefly: ignore[bad-index]


def test_install_is_the_projects_setting_else_the_first_usual_command_the_checkout_has(tmp_path: Path) -> None:
    assert parse('[run]\ninstall = ["make", "deps"]\n') == Place("direct", ("make", "deps"))
    with pytest.raises(PlaceError, match="install must be a command"):
        parse('[run]\ninstall = "make deps"\n')
    assert install_command(Place(install=("make", "deps")), tmp_path) == ("make", "deps")
    assert install_command(Place(), tmp_path) == ()  # nothing to install is not a failure
    (tmp_path / "uv.lock").write_text("", encoding="utf-8")
    assert install_command(Place(), tmp_path) == ("uv", "sync")
    (tmp_path / "justfile").write_text("bootstrap:\n    @true\n", encoding="utf-8")
    assert install_command(Place(), tmp_path) == ("just", "bootstrap")
    (tmp_path / "justfile").write_text("bootstrap:\n    @true\ninstall:\n    @true\n", encoding="utf-8")
    assert install_command(Place(), tmp_path) == ("just", "install")


def test_a_recipe_the_repository_does_not_have_is_caught_before_the_run_starts(tmp_path: Path) -> None:
    (tmp_path / "justfile").write_text("bootstrap:\n    @true\n", encoding="utf-8")
    old = compile_plan(load(HEAD + "  - {id: install, kind: tool, exec: shell, argv: [just, install]}\n"))
    with pytest.raises(ValueError, match="install runs `just install`, but this repository's justfile has no recipe 'install'"):
        preflight(old, Place(), tmp_path)
    with pytest.raises(ValueError, match=r"\[run\] install runs `just setup`"):
        preflight(compile_plan(load(BRANCHES)), Place(install=("just", "setup")), tmp_path)
    for name in ("direct", "bugfix", "auto"):  # the shipped ones ask the project, so they start on a repository with no install recipe
        preflight(compile_plan(load((WORKFLOWS / f"{name}.yaml").read_text(encoding="utf-8"))), Place(), tmp_path)
