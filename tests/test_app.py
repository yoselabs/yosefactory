from __future__ import annotations

import json
import os
import subprocess
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from yosefactory.app import ALIASES, Verbs, app
from yosefactory.publish import landing_environment
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

WORKFLOW = """\
schema: factory.workflow/2
name: default
version: 1
nodes:
  - id: implement
    kind: agent
    prompt: prompts/implement.md
  - id: checks
    kind: gate
    exec: shell
    argv: [just, check]
    depends_on: [implement]
    retry: {max: 3, goto: implement}
"""


def _repo_with_dirty_slot(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@x",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@x",
    }
    for args in (("init", "-q", "-b", "main"), ("commit", "-q", "--allow-empty", "-m", "first")):
        subprocess.run(("git", *args), cwd=repo, check=True, env=env)
    (name,) = Pool(repo, {"PATH": os.environ.get("PATH", "")}).ensure(1, "HEAD")
    (repo / ".yose" / "slots" / name / "stray.txt").write_text("keep me", encoding="utf-8")
    return repo


async def _cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, object]:
    code = await (await app.cli(aliases=ALIASES)).run(list(argv))
    return code, json.loads(capsys.readouterr().out)


async def test_workflow_plan_prints_the_dry_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / "default.yaml"
    file.write_text(WORKFLOW, encoding="utf-8")
    code, out = await _cli(capsys, "workflow", "plan", "--file", str(file))
    assert code == 0
    assert isinstance(out, dict)
    assert out["steps"] == ["implement", "checks"]
    text: object = out["text"]
    assert "on failure back to implement" in str(text)


async def test_slot_status_lists_a_blocked_slot_with_its_prompt(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _repo_with_dirty_slot(tmp_path)
    code, out = await _cli(capsys, "slot", "status", "--repo", str(repo))
    assert code == 0
    assert isinstance(out, list)
    assert out[0]["state"] == "blocked"
    assert "stray.txt" in out[0]["prompt"]


async def test_the_mcp_server_offers_the_same_verbs() -> None:
    server = await app.server()
    names = {tool.name for tool in await server.list_tools()}
    assert {"slot_status", "workflow_plan", "gate_verify"} <= names
    assert not {name for name in names if name.startswith("land")}, "landing is the owner's command line, never an agent's tool"


@runtime_checkable
class PushDeclaration(Protocol):
    destructive: bool
    idempotent: bool


@runtime_checkable
class PushVerb(Protocol):
    __verbs__: PushDeclaration


def test_the_verbs_that_push_are_declared_destructive_and_not_repeatable() -> None:
    for verb in (Verbs.land_pr, Verbs.land_batch, Verbs.land_undo):
        assert isinstance(verb, PushVerb)
        declared = verb.__verbs__
        assert isinstance(declared, PushDeclaration)
        assert (declared.destructive, declared.idempotent) == (True, False)


async def test_landing_is_on_the_command_line_and_refuses_a_repository_with_slots(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo_with_dirty_slot(tmp_path)
    code, out = await _cli(capsys, "land", "undo", "--sha", "0" * 40, "--repo", str(repo))
    assert code == 0
    assert isinstance(out, dict)
    assert out["state"] == "rejected"


def test_the_lander_pushes_with_its_own_key_when_one_is_named() -> None:
    assert "GIT_SSH_COMMAND" not in landing_environment({"PATH": "/bin"})
    env = landing_environment({"PATH": "/bin", "YOSE_LAND_SSH_KEY": "/keys/land key", "GIT_CONFIG_COUNT": "1"})
    assert env["GIT_SSH_COMMAND"] == "ssh -i '/keys/land key' -o IdentitiesOnly=yes -o IdentityAgent=none"
    assert (env["GIT_CONFIG_COUNT"], env["GIT_CONFIG_KEY_1"], env["GIT_CONFIG_VALUE_1"]) == (
        "2",
        "url.git@github.com:.pushInsteadOf",
        "https://github.com/",
    )
