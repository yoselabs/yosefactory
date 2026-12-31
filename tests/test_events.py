from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

from any_workflow import compile_plan, load

from yosefactory.agent import agent
from yosefactory.events import EventLog
from yosefactory.runner import Context
from yosefactory.serve.fold import RunFold

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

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
STREAM = [
    {
        "type": "assistant",
        "message": {
            "role": "assistant",
            "model": "m",
            "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "just test"}}],
            "usage": {"input_tokens": 10, "output_tokens": 5},
        },
    },
    {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "FAILED 1 test", "is_error": True}],
        },
    },
    {
        "type": "assistant",
        "message": {
            "role": "assistant",
            "model": "m",
            "content": [{"type": "text", "text": "fixing it"}],
            "usage": {"input_tokens": 12, "output_tokens": 7},
        },
    },
    {
        "type": "result",
        "result": "did it",
        "session_id": "s1",
        "is_error": False,
        "num_turns": 2,
        "total_cost_usd": 0.0123,
        "usage": {"input_tokens": 22, "output_tokens": 12},
    },
]


def setup_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    slot = tmp_path / "slot"
    (slot / "prompts").mkdir(parents=True)
    (slot / "prompts" / "implement.md").write_text("Implement.\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    body = "\n".join(f"echo '{json.dumps(line)}'" for line in STREAM)
    exe.write_text(f"#!/bin/sh\ncat >/dev/null\n{body}\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return slot


def test_an_agent_run_leaves_its_commands_tokens_and_cost_in_the_event_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slot = setup_agent(tmp_path, monkeypatch)
    log = EventLog(tmp_path / ".yose" / "events" / "run-1.jsonl")
    node = compile_plan(load(WORKFLOW)).steps[0].node
    outcome = agent(node, Context("t", slot, {}, "", 2, "run-1", home=slot, events=log))
    assert outcome.ok
    lines = [json.loads(x) for x in log.path.read_text(encoding="utf-8").splitlines()]
    assert all(x["at"] > 0 for x in lines)
    assert lines[0]["type"] == "start"
    assert lines[-1]["type"] == "end"
    assert lines[-1]["status"] == "done"
    assert lines[-1]["cost_usd"].hex() == (0.0123).hex(), "JSON event serialization preserves the exact cost"
    assert {x["node"] for x in lines} == {"implement"}
    assert {x["attempt"] for x in lines} == {2}
    tools = [x for x in lines if x["type"] == "tool"]
    assert [(t["text"], t["done"]) for t in tools] == [("just test", False), ("just test", True)]
    assert tools[1]["ok"] is False
    assert "FAILED 1 test" in tools[1]["out"]
    assert any(x["type"] == "assistant" and x["text"] == "fixing it" for x in lines)
    assert any(x["type"] == "tokens" and x["output"] for x in lines)


def test_a_live_run_header_names_the_harness_that_runs_the_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slot = setup_agent(tmp_path, monkeypatch)
    log = EventLog(tmp_path / "run-1.jsonl")
    node = compile_plan(load(WORKFLOW)).steps[0].node
    assert agent(node, Context("t", slot, {}, "", 1, "run-1", home=slot, events=log)).ok
    fold = RunFold("run-1")
    for line in log.path.read_text(encoding="utf-8").splitlines():
        fold.event(json.loads(line))
    assert fold.status()["harness"] == "claude"


def test_without_an_event_file_nothing_is_written_and_the_run_is_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    slot = setup_agent(tmp_path, monkeypatch)
    node = compile_plan(load(WORKFLOW)).steps[0].node
    assert agent(node, Context("t", slot, {}, "", 1, "run-1", home=slot)).ok
    assert not (tmp_path / ".yose").exists()
