"""An agent step stopped at its time limit: work it left goes to the next check, and what it used is on record either way."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from any_workflow import load

from yosefactory import usage
from yosefactory.agent import routed
from yosefactory.runner import Context

if TYPE_CHECKING:
    import pytest
    from any_workflow import Node

    from yosefactory.fakes import World

WORKFLOWS = Path(__file__).parent.parent / "workflows"
NODE = "schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n  - {id: implement, kind: agent, prompt: p.md, timeout_s: 1}\n"
USAGE = {"input_tokens": 1200, "cache_read_input_tokens": 90000, "cache_creation_input_tokens": 7000, "output_tokens": 345}
STEP = json.dumps({"type": "assistant", "message": {"id": "m1", "content": [{"type": "text", "text": "working"}], "usage": USAGE}})
# The fake agent of the end-to-end test: the whole change and its report, then it waits for a background test run that never ends.
SLOW = """
import pathlib, time
pathlib.Path("tests/test_add.py").write_text("from calc import add\\n\\n\\ndef test_add_sums():\\n    assert add(2, 3) == 5\\n")
pathlib.Path("calc.py").write_text("def add(a, b):\\n    return a + b\\n\\n\\ndef double(a):\\n    return a * 2\\n")
pathlib.Path(".yose/pr.md").write_text("# Make add return the sum\\n\\n## Proof\\nnot run: waiting\\n")
time.sleep(600)
"""


def _stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> tuple[bool, str, usage.Row]:
    """Run one agent step whose fake ``claude`` does ``body`` and then hangs past the step's one-second limit."""
    slot, home, bin_dir = tmp_path / "slot", tmp_path / "home", tmp_path / "bin"
    for folder in (slot, home, bin_dir):
        folder.mkdir()
    (home / "p.md").write_text("Do the task.\n", encoding="utf-8")
    (bin_dir / "claude").write_text(f"#!/bin/sh\ncat >/dev/null\n{body}\nsleep 30\n", encoding="utf-8")
    (bin_dir / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    identity = ("-c", "user.name=t", "-c", "user.email=t@x")
    for args in (("init", "-q"), (*identity, "commit", "-q", "--allow-empty", "-m", "first")):
        subprocess.run(("git", *args), cwd=slot, check=True)
    node: Node = load(NODE).nodes[0]
    ledger = tmp_path / "ledger.jsonl"
    outcome = routed(ledger=ledger)(node, Context("t", slot, {}, "", 1, "run-1", home=home))
    return outcome.ok, outcome.output, usage.read(ledger)[-1]


def test_work_left_by_a_step_stopped_at_its_limit_goes_to_the_next_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ok, output, row = _stopped(tmp_path, monkeypatch, f"echo '{STEP}'\necho change > made.txt")
    assert ok
    assert output.startswith("timeout: stopped at this step's limit of 1s; what it left in the slot goes to the next check.")
    assert "98200 input and 345 output tokens (partial: the run was stopped), cost unknown" in output
    assert (row["verdict"], row["usage_known"], row["input"], row["cost_usd"]) == ("timeout", "partial", 98200, None)


def test_a_step_stopped_with_nothing_in_the_slot_fails_and_still_says_what_it_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ok, output, row = _stopped(tmp_path, monkeypatch, f"echo '{STEP}'")
    assert not ok
    assert output.startswith("timeout:")
    assert "(used before it ended: 98200 input and 345 output tokens (partial: the run was stopped), cost unknown)" in output
    assert row["usage_known"] == "partial"


def test_usage_the_agent_never_reported_is_marked_unknown_not_left_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ok, output, row = _stopped(tmp_path, monkeypatch, "echo change > made.txt")
    assert ok
    assert "Used before the stop: tokens unknown, cost unknown." in output
    assert (row["usage_known"], row["input"], row["output"]) == ("unknown", None, None)


def test_direct_publishes_a_finished_change_whose_agent_was_stopped_while_waiting(world: World, tmp_path: Path) -> None:
    home = tmp_path / "flows"
    shutil.copytree(WORKFLOWS, home)
    text = (home / "direct.yaml").read_text(encoding="utf-8")
    (home / "direct.yaml").write_text(
        text.replace("    prompt: prompts/implement.md\n", "    prompt: prompts/implement.md\n    timeout_s: 3\n")
    )
    result = replace(world, workflows=home).run("direct", SLOW)
    assert result["state"] == "done", result
    assert world.ran(result) == ["install", "seal", "implement", "scope", "checks", "publish", "findings"]
    assert str(result["outputs"]["implement"]).startswith("timeout: stopped at this step's limit of 3s")  # pyrefly: ignore[bad-index]
    assert world.published() == ["Make add return the sum", "first"]
