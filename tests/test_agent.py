"""The agent executor against a fake ``claude`` on PATH: real any-agent parsing, no model, no network."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

from any_workflow import compile_plan, load

from yosefactory.agent import agent, compose
from yosefactory.place import Place
from yosefactory.runner import Context

if TYPE_CHECKING:
    from pathlib import Path

    import pytest
    from any_workflow import Node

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
    ctx = Context("fix the bug", _slot(tmp_path), {"implement": "step one"}, "gate red: lint", 2, "run-1")
    text = compose(_review(), ctx)
    assert text.startswith("Implement the task.")
    assert text.index("## Task\nfix the bug") < text.index("## Output of implement\nstep one") < text.index("gate red: lint")
    assert "attempt 1" in text


def test_a_run_that_finishes_is_ok_and_its_answer_is_the_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_claude(tmp_path, f"echo '{RESULT}'", monkeypatch)
    outcome = agent(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1"))
    assert outcome.ok
    assert "did it" in outcome.output


def test_a_run_that_dies_is_not_ok_and_says_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_claude(tmp_path, "echo boom >&2; exit 3", monkeypatch)
    outcome = agent(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1"))
    assert not outcome.ok
    assert outcome.output


def test_the_prompt_carries_only_the_outputs_of_the_nodes_it_depends_on(tmp_path: Path) -> None:
    ctx = Context("t", _slot(tmp_path), {"implement": "the diff", "unrelated": "noise " * 500}, "", 1, "run-1")
    text = compose(_review(), ctx)
    assert "## Output of implement\nthe diff" in text
    assert "noise" not in text


def test_a_long_failure_keeps_its_state_and_reason_and_loses_the_middle_of_the_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_claude(tmp_path, "yes x | head -c 9000 >&2; exit 3", monkeypatch)
    outcome = agent(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1"))
    assert not outcome.ok
    assert outcome.output.startswith("failed")  # the state leads; it is not sliced off by the tail cut
    assert len(outcome.output) <= 4000


def test_the_budget_cap_reaches_the_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = tmp_path / "argv.txt"
    _fake_claude(tmp_path, f"echo \"$@\" > {seen}\necho '{RESULT}'", monkeypatch)
    agent(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", budget_usd=0.5))
    assert "--max-budget-usd 0.5" in seen.read_text(encoding="utf-8")


def test_a_sandbox_place_reaches_the_cli_as_settings_and_the_agent_gets_no_ssh_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tmp_path / "argv.txt"
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/agent.sock")
    _fake_claude(tmp_path, f'echo "$@" > {seen}\necho "ssh=$SSH_AUTH_SOCK" >> {seen}\necho \'{RESULT}\'', monkeypatch)
    agent(_node(), Context("t", _slot(tmp_path), {}, "", 1, "run-1", place=Place("sandbox")))
    text = seen.read_text(encoding="utf-8")
    assert '"failIfUnavailable": true' in text
    assert "ssh=\n" in text
