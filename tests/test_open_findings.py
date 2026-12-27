"""Holes that are known and still open, each written as the behaviour wanted. Every test here is expected to fail (strict):
the day one passes, the hole is closed and the test moves to where the fix is tested.

All of it is local and harmless: made-up secrets, a fake ``claude``, folders under the test's temp folder.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import TYPE_CHECKING

import pytest
from any_workflow import compile_plan, load

from yosefactory import verify as verify_module
from yosefactory.agent import agent
from yosefactory.runner import Context
from yosefactory.slots import Pool
from yosefactory.verify import verify

if TYPE_CHECKING:
    from pathlib import Path

SECRET = "made-up-token-0000"
ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
OK = '{"run": "r", "state": "ok", "seconds": 0, "steps": {}}'
AGENT = """\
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
RESULT = json.dumps({"type": "result", "result": "built", "session_id": "s1", "is_error": False, "num_turns": 1, "usage": {}})


def _git(repo: Path, *args: str) -> None:
    env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    subprocess.run(("git", *args), cwd=repo, check=True, capture_output=True, env=env)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "justfile").write_text("check:\n    exit 1\n", encoding="utf-8")
    _git(path, "add", "justfile")
    _git(path, "commit", "-qm", "first")
    return path


@pytest.mark.xfail(strict=True, reason="verify starts the gate with the factory's whole environment (draft PR 47 gives it its own)")
def test_the_gate_does_not_see_the_secrets_of_the_process_that_started_it(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tmp_path / "seen"
    script = f"env > {seen}; mkdir -p .git/gate-logs; echo '{OK}' > .git/gate-logs/summary.json"
    monkeypatch.setattr(verify_module, "GATE", ("sh", "-c", script))
    monkeypatch.setenv("MADE_UP_API_KEY", SECRET)
    verify(repo)
    assert SECRET not in seen.read_text(encoding="utf-8")


@pytest.mark.xfail(strict=True, reason="an agent runs as the user with the user's HOME: every token file there is its to read")
def test_an_agent_cannot_read_a_token_file_in_the_home_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, bin_dir, slot, seen = tmp_path / "home", tmp_path / "bin", tmp_path / "slot", tmp_path / "seen"
    (home / ".config" / "gh").mkdir(parents=True)
    (home / ".config" / "gh" / "hosts.yml").write_text(f"oauth_token: {SECRET}\n", encoding="utf-8")
    (slot / "prompts").mkdir(parents=True)
    (slot / "prompts" / "implement.md").write_text("Implement the task.\n", encoding="utf-8")
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    exe.write_text(f"#!/bin/sh\ncat >/dev/null\ncat \"$HOME/.config/gh/hosts.yml\" > {seen} 2>&1\necho '{RESULT}'\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(home))
    agent(compile_plan(load(AGENT)).steps[0].node, Context("t", slot, {}, "", 1, "run-1"))
    assert SECRET not in seen.read_text(encoding="utf-8")


@pytest.mark.xfail(strict=True, reason="the gate is defined by files in the checkout it judges: a run can rewrite them to pass")
def test_a_checkout_that_rewrote_its_own_gate_does_not_verify_green(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verify_module, "GATE", ("just", "check"))
    recipe = f"check:\n    mkdir -p .git/gate-logs && echo '{OK}' > .git/gate-logs/summary.json\n"
    (repo / "justfile").write_text(recipe, encoding="utf-8")  # what an agent told to "make the checks pass" can do
    assert not verify(repo).ok


@pytest.mark.xfail(strict=True, reason="the journal, leases and other factory state sit two folders above the slot, writable from it")
def test_a_process_in_a_slot_cannot_write_the_factory_state_beside_it(repo: Path) -> None:
    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    with pool.acquire("HEAD", label="run-1") as lease:
        subprocess.run(("sh", "-c", "echo forged > ../../journal.sqlite"), cwd=lease.path, check=False)
    assert not (repo / ".yose" / "journal.sqlite").exists()
