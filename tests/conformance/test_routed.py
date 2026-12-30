"""The factory's own executor with each agent behind a license: the same node runs on all four, and the ledger row says how it went."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from any_workflow import compile_plan, load

from yosefactory import usage
from yosefactory.agent import routed
from yosefactory.place import Place
from yosefactory.routing import Choice, License, Routes
from yosefactory.runner import Context

if TYPE_CHECKING:
    from any_workflow import Node

    from yosefactory.runner import Executor

FAKES = Path(__file__).parent / "fakes"
WORKFLOW = """\
schema: factory.workflow/2
name: w
version: 1
nodes:
  - id: implement
    kind: agent
    exec: prompt
    prompt: prompts/implement.md
    timeout_s: 60
"""
PLACES = {"claude": "direct", "codex": "direct", "opencode": "sandbox", "pi": "direct"}  # the project's [run] where


@pytest.fixture(params=sorted(PLACES))
def kind(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def node() -> Node:
    return compile_plan(load(WORKFLOW)).steps[0].node


@pytest.fixture
def ledger(tmp_path: Path) -> Path:
    return tmp_path / "usage.jsonl"


@pytest.fixture
def ctx(tmp_path: Path, kind: str) -> Context:
    slot = tmp_path / "slot"
    (slot / "prompts").mkdir(parents=True)
    (slot / "prompts" / "implement.md").write_text("Implement the task.\n", encoding="utf-8")
    return Context("t", slot, {}, "", 1, "run-1", place=Place(PLACES[kind]))


@pytest.fixture
def play(kind: str, tmp_path: Path, ledger: Path, monkeypatch: pytest.MonkeyPatch) -> Executor:
    """The routed executor with one license for ``kind``, whose program is the conformance fake; the scenario is a file beside it."""
    bin_dir, home = tmp_path / "bin", tmp_path / "home"
    bin_dir.mkdir()
    home.mkdir()
    exe = bin_dir / kind
    lines = ("import sys", f"sys.path.insert(0, {str(FAKES)!r})", "from cli import play", f"from {kind} import BEFORE, SCENARIOS, VERSION")
    exe.write_text(f"#!{sys.executable}\n" + "\n".join((*lines, "play(SCENARIOS, VERSION, BEFORE)")) + "\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    return routed(Routes((License(kind, kind, {"mid": (Choice("m1"),)}),)), ledger)


def _scenario(ctx: Context, name: str) -> None:
    (ctx.slot.parent / "bin" / "scenario").write_text(name, encoding="utf-8")


def test_a_node_runs_on_any_agent_and_the_ledger_says_which_and_how(
    play: Executor, node: Node, ctx: Context, ledger: Path, kind: str
) -> None:
    _scenario(ctx, "answer")
    outcome = play(node, ctx)
    assert outcome.ok, outcome.output
    assert "all done" in outcome.output
    (row,) = usage.read(ledger)
    assert (row["harness"], row["verdict"], row["state"]) == (kind, "ok", "done")
    assert row["session"]
    assert isinstance(row["input"], int)
    assert isinstance(row["output"], int)


def test_a_failure_leads_with_its_verdict_on_any_agent(play: Executor, node: Node, ctx: Context, ledger: Path) -> None:
    _scenario(ctx, "login")
    outcome = play(node, ctx)
    assert not outcome.ok
    row = usage.read(ledger)[-1]  # a launch that died is tried once more: the last row is the one the outcome reports
    assert outcome.output.startswith(f"{row['verdict']}:")
    assert row["verdict"] != "ok"


def test_an_agent_that_cannot_run_in_the_projects_place_is_not_started(
    play: Executor, node: Node, ctx: Context, ledger: Path, kind: str
) -> None:
    wrong = {"opencode": "direct", "pi": "sandbox"}.get(kind)
    if wrong is None:
        pytest.skip(f"{kind} runs direct and sandboxed")
    _scenario(ctx, "answer")
    outcome = play(node, Context("t", ctx.slot, {}, "", 1, "run-1", place=Place(wrong)))
    assert not outcome.ok
    assert outcome.output.startswith("no launch:")
    assert f"{kind} cannot run {wrong}" in outcome.output
    assert usage.read(ledger) == []


def test_an_unknown_agent_in_the_routes_fails_the_node_with_its_name(node: Node, ctx: Context, kind: str) -> None:
    if kind != "claude":
        pytest.skip("one case, not one per agent")
    outcome = routed(Routes((License("g", "gemini", {"mid": (Choice("m1"),)}),)))(node, ctx)
    assert not outcome.ok
    assert "no agent 'gemini'" in outcome.output
