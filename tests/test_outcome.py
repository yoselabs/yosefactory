from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from any_pipeline import MemoryJournal
from any_workflow import compile_plan, load

from yosefactory import agent as agent_module
from yosefactory import runner, writers
from yosefactory.adapters import AgentReport, Usage
from yosefactory.agent import routed
from yosefactory.runner import Context, Outcome

if TYPE_CHECKING:
    from pathlib import Path

_INTERRUPTED_OUTCOMES = ("timeout", "handover")
_CONTEXT_OUTCOMES = ("handover", "advisory")

MEASURED = Usage(input=42, cached=20, output=7, reasoning=3, requests=2, incomplete=True, cache_write=5)
WORKFLOW = "schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n  - {id: work, kind: agent, prompt: p.md}\n"


@pytest.mark.parametrize("case", ["failed", "timeout", "handover", "advisory", "halted", "throttled"])
def test_terminal_paths_keep_the_launch_measurements(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    (tmp_path / "p.md").write_text("Do it.", encoding="utf-8")
    node = load(WORKFLOW.replace("prompt: p.md", "prompt: p.md, role: advisory") if case == "advisory" else WORKFLOW).nodes[0]
    report = AgentReport(
        kind="claude",
        state="failed",
        verdict="limit" if case == "throttled" else "timeout" if case in _INTERRUPTED_OUTCOMES else "failed",
        reason="test stop",
        usage=MEASURED,
        cost_usd=0.25,
        ref="session-1",
        turns=2,
    )

    def launch(*args: object) -> AgentReport:
        return report

    def spare(*args: object) -> set[str]:
        return set()

    def left_work(*args: object) -> bool:
        return case == "handover"

    monkeypatch.setattr(agent_module, "_spare", spare)
    monkeypatch.setattr(agent_module, "_left_work", left_work)
    if case == "halted":
        writers.halt(tmp_path)
    outcome = routed(launch=launch)(node, Context("task", tmp_path, {}, "", 1, "run-1", home=tmp_path))
    assert outcome.ok is (case in _CONTEXT_OUTCOMES)
    assert (outcome.wait_until is not None) is (case == "throttled")
    assert outcome.usage == MEASURED
    assert outcome.cost_usd == 0.25
    assert outcome.session == "session-1"
    assert outcome.turns == 2


@pytest.mark.parametrize("ok", [True, False])
def test_journal_round_trip_keeps_typed_measurements(*, ok: bool) -> None:
    outcome = Outcome(ok, "answer", final=True, usage=MEASURED, cost_usd=0.25, turns=2, session="session-1")
    encoded = runner.encode_outcome(outcome)
    assert json.loads(encoded)["usage"]["cache_write"] == 5
    restored = runner.decode_outcome(encoded)
    assert restored == outcome
    assert isinstance(restored.usage, Usage)


@pytest.mark.parametrize("final", [False, True])
def test_old_journal_entries_have_unknown_measurements(*, final: bool) -> None:
    old = {"ok": False, "output": "old failure", **({"final": True} if final else {})}
    outcome = runner.decode_outcome(json.dumps(old))
    assert outcome == Outcome(ok=False, output="old failure", final=final)
    assert outcome.usage == Usage()
    assert outcome.cost_usd is None
    assert outcome.turns is None
    assert outcome.session is None
    assert json.loads(runner.encode_outcome(outcome)) == old


def test_journal_keeps_reported_zeroes_distinct_from_unknown() -> None:
    outcome = Outcome(ok=True, output="answer", usage=Usage(input=0, output=0, incomplete=False), cost_usd=0.0, turns=0)
    assert runner.decode_outcome(runner.encode_outcome(outcome)) == outcome
    assert runner.decode_outcome(runner.encode_outcome(outcome)).usage.cached is None


async def test_a_measured_journal_entry_is_replayed_without_executing(tmp_path: Path) -> None:
    journal = MemoryJournal()
    plan = compile_plan(load(WORKFLOW))
    calls = []

    def execute(*args: object) -> Outcome:
        calls.append(args)
        return Outcome(ok=True, output="answer", usage=MEASURED, cost_usd=0.25, turns=2, session="session-1")

    ctx = Context("task", tmp_path, {}, "", 1, "run-1", home=tmp_path)
    first = await runner.execute_nodes(plan, ctx, journal=journal, guard=lambda: None, executors={"prompt": execute})
    resumed = await runner.execute_nodes(plan, ctx, journal=journal, guard=lambda: None, executors={"prompt": execute})
    assert len(calls) == 1
    assert resumed.outputs == first.outputs == {"work": "answer"}
    assert resumed.state == "done"
    assert resumed.ran == ()
