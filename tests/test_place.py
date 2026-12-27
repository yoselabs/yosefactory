"""The place a project sets, the environment each role gets, and what a sandbox place changes."""

from __future__ import annotations

import json
import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from yosefactory import bootstrap
from yosefactory.place import Place, PlaceError, claude_settings, env_for, load, parse, refuse_unprotected
from yosefactory.verify import verify

if TYPE_CHECKING:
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


def test_a_ref_that_does_not_exist_is_an_error_not_a_direct_place(tmp_path: Path) -> None:
    repo = _repo(tmp_path, '[run]\nwhere = "sandbox"\n')
    for ref in ("origin/main", "no-such-branch"):
        with pytest.raises(PlaceError, match="not a commit"):
            load(repo, ref)
    with pytest.raises(PlaceError):
        load(tmp_path, "main")  # not a repository


def test_a_check_cannot_ask_the_users_git_credential_helper(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".git-credentials").write_text("https://someone:FAKE-token@git.example.invalid\n", encoding="utf-8")
    (home / ".gitconfig").write_text("[credential]\n\thelper = store\n", encoding="utf-8")
    ambient = {"PATH": os.environ["PATH"], "HOME": str(home)}

    def asked(role: str) -> str:
        fill = ("git", "credential", "fill")
        query = "protocol=https\nhost=git.example.invalid\n\n"
        return subprocess.run(
            fill, env=env_for(role, ambient), input=query, cwd=tmp_path, check=False, capture_output=True, text=True
        ).stdout

    assert "FAKE-token" in asked("tool")
    assert "FAKE-token" not in asked("check")


def test_bootstrap_commands_get_the_tool_environment_not_the_callers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GH_TOKEN", "ghp_x")
    assert bootstrap._run(("sh", "-c", "echo [$GH_TOKEN]"), tmp_path) == (0, "[]\n")


def test_an_unknown_place_is_refused_by_name() -> None:
    with pytest.raises(PlaceError, match="direct, sandbox"):
        parse('[run]\nwhere = "docker"\n')
    with pytest.raises(PlaceError, match="not TOML"):
        parse("[run")


def test_a_check_gets_no_credential_no_ssh_agent_and_nothing_the_caller_added() -> None:
    env = env_for("check", AMBIENT)
    assert env == {
        "PATH": "/bin",
        "HOME": "/home/u",
        "HTTPS_PROXY": "http://proxy:1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }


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


def test_an_agent_launch_caps_command_output_and_skips_auto_memory_unless_the_owner_chose_otherwise() -> None:
    agent = env_for("agent", AMBIENT)
    assert agent["BASH_MAX_OUTPUT_LENGTH"] == "15000"
    assert agent["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert env_for("agent", {**AMBIENT, "BASH_MAX_OUTPUT_LENGTH": "40000"})["BASH_MAX_OUTPUT_LENGTH"] == "40000"
    assert "BASH_MAX_OUTPUT_LENGTH" not in env_for("check", AMBIENT)


def test_protect_is_off_by_default_and_leaves_a_direct_run_alone() -> None:
    assert parse("").protect is False
    assert claude_settings(parse('[run]\nwhere = "direct"\n')) == ""


def test_protect_gives_claude_one_deny_list_in_every_layer_and_cannot_be_dodged() -> None:
    place = parse('[run]\nprotect = true\ndeny = ["~/Secret"]\n')
    got = json.loads(claude_settings(place))
    assert got["sandbox"]["enabled"] is True
    assert got["sandbox"]["failIfUnavailable"] is True
    assert got["sandbox"]["allowUnsandboxedCommands"] is False
    assert "~/.ssh" in got["sandbox"]["filesystem"]["denyRead"]
    assert "~/Secret" in got["sandbox"]["filesystem"]["denyRead"]
    assert "Read(~/.ssh/**)" in got["permissions"]["deny"]
    assert got["permissions"]["blockReadsOutsideWorkingDirectories"] is True


def test_protect_refuses_an_agent_it_cannot_protect_instead_of_running_it_bare() -> None:
    refuse_unprotected(Place(protect=True), "claude")
    refuse_unprotected(Place(), "codex")
    with pytest.raises(ValueError, match="cannot be protected"):
        refuse_unprotected(Place(protect=True), "codex")


def test_a_bad_protect_setting_is_refused_by_name() -> None:
    with pytest.raises(PlaceError, match="protect"):
        parse('[run]\nprotect = "yes"\n')
