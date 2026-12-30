from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from any_sandbox import Box
from any_workflow import compile_plan, load

from yosefactory import agent as agent_module
from yosefactory import usage
from yosefactory.adapters import AgentReport, Launch, adapter
from yosefactory.agent import agent, compose, routed
from yosefactory.place import Place
from yosefactory.routing import Choice, License, Pick, Routes
from yosefactory.runner import Context

if TYPE_CHECKING:
    from pathlib import Path

    from any_workflow import Node

SOON = int(time.time()) + 3600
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
  - id: review
    kind: agent
    exec: prompt
    prompt: prompts/implement.md
    depends_on: [implement]
    timeout_s: 60
"""
RESULT = json.dumps(
    {
        "type": "result",
        "result": "did it",
        "session_id": "s1",
        "is_error": False,
        "num_turns": 1,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
)


def _node() -> Node:
    return compile_plan(load(WORKFLOW)).steps[0].node


def _review() -> Node:
    return compile_plan(load(WORKFLOW)).steps[1].node


def _slot(tmp_path: Path) -> Path:
    slot = tmp_path / "slot"
    (slot / "prompts").mkdir(parents=True)
    (slot / "prompts" / "implement.md").write_text("Implement the task.\n", encoding="utf-8")
    return slot


def _fake_claude(tmp_path: Path, body: str, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    exe.write_text(f"#!/bin/sh\ncat >/dev/null\n{body}\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def test_the_prompt_is_the_file_then_the_task_the_earlier_outputs_and_the_last_failure(tmp_path: Path) -> None:
    ctx = Context("fix the bug", _slot(tmp_path), {"implement": "step one"}, "gate red: lint", 2, "run-1", home=tmp_path / "slot")
    text = compose(_review(), ctx)
    assert text.startswith("Implement the task.")
    assert text.index("## Task\nfix the bug") < text.index("## Output of implement\nstep one") < text.index("gate red: lint")
    assert "attempt 1" in text


def test_a_run_that_finishes_is_ok_and_its_answer_is_the_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_claude(tmp_path, f"echo '{RESULT}'", monkeypatch)
    outcome = agent(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot"))
    assert outcome.ok
    assert "did it" in outcome.output


def test_a_run_that_dies_is_not_ok_and_says_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_claude(tmp_path, "echo boom >&2; exit 3", monkeypatch)
    outcome = agent(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot"))
    assert not outcome.ok
    assert outcome.output


def test_the_prompt_carries_only_the_outputs_of_the_nodes_it_depends_on(tmp_path: Path) -> None:
    ctx = Context("t", _slot(tmp_path), {"implement": "the diff", "unrelated": "noise " * 500}, "", 1, "run-1", home=tmp_path / "slot")
    text = compose(_review(), ctx)
    assert "## Output of implement\nthe diff" in text
    assert "noise" not in text


def test_a_long_failure_keeps_its_state_and_reason_and_loses_the_middle_of_the_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_claude(tmp_path, "yes x | head -c 9000 >&2; exit 3", monkeypatch)
    outcome = agent(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot"))
    assert not outcome.ok
    assert outcome.output.startswith("failed")
    assert len(outcome.output) <= 4000


def test_the_budget_cap_reaches_the_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = tmp_path / "argv.txt"
    _fake_claude(tmp_path, f"echo \"$@\" > {seen}\necho '{RESULT}'", monkeypatch)
    agent(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot", budget_usd=0.5))
    assert "--max-budget-usd 0.5" in seen.read_text(encoding="utf-8")


def test_a_sandbox_place_reaches_the_cli_as_settings_and_the_agent_gets_no_ssh_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tmp_path / "argv.txt"
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/agent.sock")
    _fake_claude(tmp_path, f'echo "$@" > {seen}\necho "ssh=$SSH_AUTH_SOCK" >> {seen}\necho \'{RESULT}\'', monkeypatch)
    agent(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot", place=Place("sandbox")))
    text = seen.read_text(encoding="utf-8")
    assert '"failIfUnavailable": true' in text
    assert "ssh=\n" in text


LIMIT = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "rateLimitType": "five_hour", "resetsAt": SOON}})
REFUSED = json.dumps({"type": "result", "result": "session limit reached", "session_id": "s1", "is_error": True, "num_turns": 0})
USED = json.dumps(
    {
        "type": "result",
        "result": "did it",
        "session_id": "s2",
        "is_error": False,
        "num_turns": 1,
        "total_cost_usd": 0.25,
        "usage": {"input_tokens": 100, "cache_read_input_tokens": 900, "output_tokens": 40},
    }
)
TWO = Routes(
    licenses=(
        License("first", "claude", {"mid": (Choice("sonnet", "medium"),)}),
        License("second", "claude", {"mid": (Choice("other"),)}, exe="claude2"),
    )
)


def _second_claude(tmp_path: Path, body: str) -> None:
    exe = tmp_path / "bin" / "claude2"
    exe.write_text(f"#!/bin/sh\ncat >/dev/null\n{body}\n", encoding="utf-8")
    exe.chmod(0o755)


def test_the_routed_model_and_effort_reach_the_cli_and_the_launch_is_a_ledger_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen, ledger = tmp_path / "argv.txt", tmp_path / ".yose" / usage.LEDGER
    _fake_claude(tmp_path, f"echo \"$@\" > {seen}\necho '{USED}'", monkeypatch)
    outcome = routed(TWO, ledger)(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot"))
    assert outcome.ok
    assert "--model sonnet --effort medium" in seen.read_text(encoding="utf-8")
    (row,) = usage.read(ledger)
    assert (row["license"], row["tier"], row["model"], row["state"], row["exhaustion"]) == ("first", "mid", "sonnet", "done", "none")
    assert (row["run"], row["node"], row["attempt"], row["cost_usd"], row["output"]) == ("run-1", "implement", 1, 0.25, 40)


def test_an_exhausted_license_hands_the_node_to_the_next_and_stays_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = tmp_path / ".yose" / usage.LEDGER
    _fake_claude(tmp_path, f"echo '{LIMIT}'; echo '{REFUSED}'; exit 1", monkeypatch)
    _second_claude(tmp_path, f"echo '{RESULT}'")
    execute = routed(TWO, ledger)
    assert execute(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot")).ok
    first, second = usage.read(ledger)
    assert (first["license"], first["exhaustion"], first["window"], first["resets_at"]) == ("first", "window_exhausted", "five_hour", SOON)
    assert (second["license"], second["state"]) == ("second", "done")
    assert "first is exhausted" in str(second["why"])
    assert routed(TWO, ledger)(_node(), Context("t", tmp_path / "slot", {}, "", 1, "run-2", home=tmp_path / "slot")).ok
    assert [r["license"] for r in usage.read(ledger)] == ["first", "second", "second"]


def test_with_no_license_open_the_node_asks_to_wait_until_the_reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_claude(tmp_path, f"echo '{LIMIT}'; echo '{REFUSED}'; exit 1", monkeypatch)
    outcome = agent(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot"))
    assert not outcome.ok
    assert outcome.wait_until == SOON
    assert "waiting for quota" in outcome.output


def test_a_codex_license_runs_codex_exec_with_its_model_effort_and_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen, ledger = tmp_path / "slot" / "argv.txt", tmp_path / ".yose" / usage.LEDGER
    lines = (
        {"type": "thread.started", "thread_id": "t1"},
        {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "did it"}},
        {"type": "turn.completed", "usage": {"input_tokens": 50, "cached_input_tokens": 20, "output_tokens": 7}},
    )
    _fake_claude(tmp_path, "exit 9", monkeypatch)
    exe = tmp_path / "bin" / "codex"
    exe.write_text(
        "#!/bin/sh\ncat >/dev/null\n" + f'echo "$@" > {seen}\n' + "".join(f"echo '{json.dumps(x)}'\n" for x in lines), encoding="utf-8"
    )
    exe.chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    routes = Routes(licenses=(License("codex", "codex", {"mid": (Choice("gpt-mid", "medium"),)}),))
    outcome = routed(routes, ledger)(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot"))
    assert outcome.ok
    assert "did it" in outcome.output
    argv = seen.read_text(encoding="utf-8")
    assert argv.startswith("exec -m gpt-mid")
    assert "-s workspace-write" in argv
    (row,) = usage.read(ledger)
    assert (row["harness"], row["model"], row["effort"], row["input"], row["cached"], row["output"]) == (
        "codex",
        "gpt-mid",
        "medium",
        50,
        20,
        7,
    )


CREDITS = json.dumps(
    {
        "type": "rate_limit_event",
        "rate_limit_info": {"status": "allowed", "rateLimitType": "five_hour", "resetsAt": SOON, "isUsingOverage": True},
    }
)


def test_a_license_without_credits_is_stopped_when_the_plan_starts_billing_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = tmp_path / ".yose" / usage.LEDGER
    _fake_claude(tmp_path, f"echo '{CREDITS}'; sleep 50; echo '{RESULT}'", monkeypatch)
    _second_claude(tmp_path, f"echo '{RESULT}'")
    assert routed(TWO, ledger)(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot")).ok
    first, second = usage.read(ledger)
    assert (first["license"], first["exhaustion"], first["on_credits"], first["resets_at"]) == ("first", "usage_credits", True, SOON)
    assert first["state"] != "done"
    assert float(str(first["seconds"])) < 30
    assert second["license"] == "second"
    assert usage.blocked(usage.read(ledger), time.time(), 1800) == {"first": SOON}


def test_a_license_that_allows_credits_runs_on_and_the_row_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = tmp_path / ".yose" / usage.LEDGER
    paid = Routes(licenses=(License("first", "claude", {"mid": (Choice("sonnet"),)}, credits=True),))
    _fake_claude(tmp_path, f"echo '{CREDITS}'; echo '{RESULT}'", monkeypatch)
    assert routed(paid, ledger)(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot")).ok
    (row,) = usage.read(ledger)
    assert (row["state"], row["exhaustion"], row["on_credits"]) == ("done", "none", True)
    assert usage.report([row], 1.0)[0]["on_credits"] == 1


def test_a_refusal_whose_reset_is_already_over_is_not_launched_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    count = tmp_path / "count"
    over = LIMIT.replace(str(SOON), "1")
    _fake_claude(tmp_path, f"echo x >> {count}; echo '{over}'; echo '{REFUSED}'; exit 1", monkeypatch)
    one = Routes(licenses=(License("first", "claude", {"mid": (Choice("sonnet"),)}),), retry_unknown_s=600)
    outcome = routed(one, tmp_path / "state" / usage.LEDGER, clock=lambda: 1000.0)(
        _node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", home=tmp_path / "slot")
    )
    assert outcome.wait_until == 1600.0
    assert len(count.read_text(encoding="utf-8").splitlines()) == 1


@pytest.mark.parametrize("where", ["direct", "sandbox"])
@pytest.mark.parametrize("sandbox", ["", "read-only", "workspace-write", "danger-full-access"])
def test_codex_routes_cannot_loosen_the_project_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str, sandbox: str) -> None:
    launches: list[Launch] = []
    report = AgentReport("codex", "done", "ok")

    class FakeAdapter:
        exe = "codex"

        def start(self, launch: Launch, *_args: object, **_kwargs: object) -> AgentReport:
            launches.append(launch)
            return report

    def fake_adapter(_kind: str) -> FakeAdapter:
        return FakeAdapter()

    def fake_policy(*_args: object) -> Box:
        return Box(writable=(tmp_path,))

    monkeypatch.setattr(agent_module, "adapter", fake_adapter)
    monkeypatch.setattr(agent_module.box, "policy", fake_policy)
    lic = License("codex", "codex", {"mid": (Choice("model"),)}, sandbox=sandbox)
    ctx = Context("t", tmp_path, {}, "", 1, "run-1", place=Place(where))
    assert agent_module.launch_agent(_node(), ctx, Pick(lic, Choice("model"), "mid", "test"), "prompt", {}) is report
    (launch,) = launches
    if sandbox == "danger-full-access":
        assert launch.place == where
        assert launch.codex_sandbox == ("workspace-write" if where == "sandbox" else "")
    else:
        assert launch.place == "sandbox"
        assert launch.codex_sandbox == sandbox


@pytest.mark.parametrize("role", ["reviewer", "advisory"])
@pytest.mark.parametrize("where", ["direct", "sandbox"])
@pytest.mark.parametrize("sandbox", ["", "read-only", "workspace-write", "danger-full-access"])
def test_codex_reviews_always_use_read_only_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, role: str, where: str, sandbox: str
) -> None:
    launches: list[Launch] = []

    def start(_self: object, launch: Launch, *_args: object, **_kwargs: object) -> AgentReport:
        launches.append(launch)
        return AgentReport("codex", "done", "ok")

    monkeypatch.setattr("yosefactory.adapters.Adapter.start", start)
    monkeypatch.setattr(agent_module.box, "check", lambda: None)
    lic = License("codex", "codex", {"mid": (Choice("model"),)}, sandbox=sandbox)
    ctx = Context("t", _slot(tmp_path), {}, "", 1, "r", place=Place(where))
    agent_module.launch_agent(replace(_node(), role=role), ctx, Pick(lic, Choice("model"), "mid", "test"), "prompt", {})
    (launch,) = launches
    chosen = adapter("codex")
    spec = chosen.harness({}, tmp_path).launch_spec(chosen.inputs(launch, chosen.place(launch), {}, "codex"))
    assert spec.argv[spec.argv.index("-s") + 1] == "read-only"
    assert launch.box is not None
    assert launch.read_only
