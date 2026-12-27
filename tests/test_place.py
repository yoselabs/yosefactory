"""The place a project sets, the environment each role gets, and what a sandbox place changes."""

from __future__ import annotations

import json
import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from yosefactory import verify as verify_module
from yosefactory.place import Place, PlaceError, claude_settings, env_for, load, parse
from yosefactory.verify import verify

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

AMBIENT = {
    "PATH": "/bin",
    "HOME": "/home/u",
    "SSH_AUTH_SOCK": "/run/agent.sock",
    "GH_TOKEN": "ghp_x",
    "ANTHROPIC_API_KEY": "sk-x",
    "CLAUDE_CONFIG_DIR": "/home/u/.claude-work",
    "YOSE_EVENTS": "/somewhere/else",
    "HTTPS_PROXY": "http://proxy:1",
}


def _git(repo: Path, *args: str) -> None:
    subprocess.run(("git", "-c", "user.name=t", "-c", "user.email=t@t", *args), cwd=repo, check=True, capture_output=True)


def _repo(tmp_path: Path, toml: str | None) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("x\n", encoding="utf-8")
    if toml is not None:
        (repo / "yose.toml").write_text(toml, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    return repo


def test_a_project_without_the_file_runs_directly(tmp_path: Path) -> None:
    assert load(_repo(tmp_path, None), "main") == Place("direct")
    assert parse("") == Place("direct")


def test_the_place_is_read_from_the_ref_not_from_the_working_files(tmp_path: Path) -> None:
    repo = _repo(tmp_path, '[run]\nwhere = "sandbox"\n')
    (repo / "yose.toml").write_text('[run]\nwhere = "direct"\n', encoding="utf-8")  # what a run could write in its slot
    assert load(repo, "main") == Place("sandbox")


def test_an_unknown_place_is_refused_by_name() -> None:
    with pytest.raises(PlaceError, match="direct, sandbox"):
        parse('[run]\nwhere = "docker"\n')
    with pytest.raises(PlaceError, match="not TOML"):
        parse("[run")


def test_a_check_gets_no_credential_no_ssh_agent_and_nothing_the_caller_added() -> None:
    env = env_for("check", AMBIENT)
    assert env == {"PATH": "/bin", "HOME": "/home/u", "HTTPS_PROXY": "http://proxy:1"}


def test_the_agent_keeps_its_login_folder_and_gets_no_ssh_agent_while_a_tool_step_can_push() -> None:
    agent = env_for("agent", AMBIENT)
    assert agent["CLAUDE_CONFIG_DIR"] == "/home/u/.claude-work"
    assert "SSH_AUTH_SOCK" not in agent
    assert "GH_TOKEN" not in agent
    assert env_for("tool", AMBIENT)["SSH_AUTH_SOCK"] == "/run/agent.sock"


def test_the_gate_is_spawned_with_the_check_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path, None)
    monkeypatch.setenv("GH_TOKEN", "ghp_x")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/agent.sock")
    steps = {"lint": {"step": "lint", "status": "pass", "why": "ran", "seconds": 1, "log": ""}}
    summary = json.dumps({"run": "r", "state": "ok", "seconds": 1, "steps": steps})
    uv = tmp_path / "bin" / "uv"  # the gate command is `uv run just check`: this one writes down the environment it was given
    uv.parent.mkdir()
    uv.write_text(f"#!/bin/sh\nenv > {tmp_path}/env.txt\nmkdir -p .git/gate-logs\necho '{summary}' > .git/gate-logs/summary.json\n")
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", f"{uv.parent}{os.pathsep}{os.environ['PATH']}")
    assert verify(repo).ok
    seen = (tmp_path / "env.txt").read_text(encoding="utf-8")
    assert "PATH=" in seen
    assert "GH_TOKEN" not in seen
    assert "SSH_AUTH_SOCK" not in seen


def test_a_sandboxed_agent_runs_its_commands_in_a_sandbox_it_cannot_switch_off_and_a_direct_one_is_left_alone() -> None:
    assert json.loads(claude_settings(Place("sandbox"))) == {
        "sandbox": {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False}
    }
    assert claude_settings(Place()) == ""
