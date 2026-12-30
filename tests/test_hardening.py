"""Bad input does not steer the factory: a gate log outside its folder is not read, a slot's git config runs nothing, a run id is plain."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from any_workflow import compile_plan, load

from yosefactory import verify as verify_module
from yosefactory.app import Verbs
from yosefactory.protected import protected, touched
from yosefactory.review import _diff
from yosefactory.slots import Pool
from yosefactory.verify import failure_report, read_summary, verify

SECRET = "made-up-token-0000"
ENV = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
FIRST_RUN = Path(__file__).parent.parent / "workflows" / "first-ogy-run.yaml"


def _git(repo: Path, *args: str) -> str:
    env = {**ENV, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
    return subprocess.run(("git", *args), cwd=repo, check=False, capture_output=True, text=True, env=env).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("one", encoding="utf-8")
    _git(path, "add", "a.txt")
    _git(path, "commit", "-qm", "first")
    return path


def _summary(log: Path) -> str:
    steps = {"test": {"step": "test", "status": "FAIL", "why": "ran", "seconds": 1, "log": str(log)}}
    return json.dumps({"run": "r1", "state": "FAIL", "seconds": 1, "steps": steps})


def _gate_leaving(repo: Path, log: Path, link_to: Path | None = None) -> str:
    """Run verify with a gate that names ``log`` as the failed step's log (a link to ``link_to`` when given); the failure report."""
    folder = repo / ".git" / "gate-logs"

    def spawn(_argv: tuple[str, ...], _cwd: Path) -> int:
        log.parent.mkdir(parents=True, exist_ok=True)
        if link_to is not None:
            log.symlink_to(link_to)
        elif not log.exists():
            log.write_text("assert 1 == 2", encoding="utf-8")
        (folder / "summary.json").write_text(_summary(log), encoding="utf-8")
        return 1

    folder.mkdir(exist_ok=True)
    return failure_report(verify(repo, spawn=spawn))


def test_a_step_log_inside_the_gate_folder_is_read(repo: Path) -> None:
    assert "assert 1 == 2" in _gate_leaving(repo, repo / ".git" / "gate-logs" / "r1" / "test.log")


def test_a_step_log_that_is_a_link_out_of_the_gate_folder_is_not_read(repo: Path, tmp_path: Path) -> None:
    """A test run by the gate can swap its own log for a link to any file; the report goes into prompts and comments."""
    secret = tmp_path / "home" / "token"
    secret.parent.mkdir()
    secret.write_text(SECRET, encoding="utf-8")
    report = _gate_leaving(repo, repo / ".git" / "gate-logs" / "r1" / "test.log", link_to=secret)
    assert SECRET not in report
    assert "not read" in report


def test_a_step_log_named_outside_the_gate_folder_is_not_read(repo: Path, tmp_path: Path) -> None:
    secret = tmp_path / "token"
    secret.write_text(SECRET, encoding="utf-8")
    report = _gate_leaving(repo, secret)
    assert SECRET not in report
    assert "not read" in report


def test_the_failure_report_never_follows_a_link(tmp_path: Path) -> None:
    secret, log = tmp_path / "token", tmp_path / "test.log"
    secret.write_text(SECRET, encoding="utf-8")
    log.symlink_to(secret)
    report = failure_report(read_summary(_summary(log)))
    assert SECRET not in report
    assert "(log is a link, not read)" in report


def _plant(repo: Path, marker: Path) -> None:
    """What an agent in a slot can leave in the git folder every slot shares: an fsmonitor command and a hook."""
    script = repo / ".git" / "planted.sh"
    script.write_text(f"#!/bin/sh\necho ran >> {marker}\n", encoding="utf-8")
    script.chmod(0o755)
    hook = repo / ".git" / "hooks" / "reference-transaction"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
    hook.chmod(0o755)
    _git(repo, "config", "core.fsmonitor", str(script))


def test_git_config_and_hooks_planted_from_a_slot_run_nothing_in_the_factory(repo: Path, tmp_path: Path) -> None:
    marker = tmp_path / "marker"
    _plant(repo, marker)
    _git(repo, "status")
    _git(repo, "update-ref", "refs/heads/probe", "HEAD")
    assert marker.exists()  # the plant is live: plain git runs it
    marker.unlink()

    pool = Pool(repo, ENV)
    pool.ensure(1, "HEAD")
    pool.status()
    with pool.acquire("HEAD", label="run-1") as lease:
        verify_module._snapshot(lease.path)
        verify_module._gate_dir(lease.path)
    assert not marker.exists()


def test_first_run_no_longer_embeds_run_id_in_shell_source() -> None:
    commit = next(s.node for s in compile_plan(load(FIRST_RUN.read_text(encoding="utf-8"))).steps if s.node.id == "commit")
    assert "-c" not in commit.argv
    assert all("{run}" not in argument for argument in commit.argv)


@pytest.mark.parametrize("run_id", ["x; touch pwned; #", "../../outside", "-rf", "", "a" * 65, "a/b", "$(id)"])
async def test_an_unsafe_run_id_is_refused_before_anything_starts(run_id: str, tmp_path: Path) -> None:
    result = await Verbs().run(str(FIRST_RUN), str(tmp_path), "t", run_id)
    assert (result["state"], result["kind"]) == ("refused", "ValueError")  # a refusal is a result the caller can read
    assert "run_id" in str(result["reason"])
    assert not (tmp_path / ".yose").exists()


async def test_a_base_that_reads_as_an_option_is_refused(tmp_path: Path) -> None:
    result = await Verbs().run(str(FIRST_RUN), str(tmp_path), "t", "run-1", "--upload-pack=x")
    assert result["state"] == "refused"
    assert "base" in str(result["reason"])


@pytest.mark.parametrize(
    "path",
    [
        "justfile",
        "Justfile",
        ".Config/blueprint/base.just",
        ".config/yose-land.toml",
        ".github/workflows/ci.yml",
        "pytest.ini",
        "conftest.py",
        "tests/deep/conftest.py",
        "src/sitecustomize.py",
        "PyProject.toml",
        ".claude/settings.json",
        ".MCP.json",
        "AGENTS.md",
        "yose.toml",
    ],
)
def test_paths_that_decide_a_verdict_or_instruct_an_agent_are_protected(path: str) -> None:
    assert protected(path)


def test_ordinary_source_and_tests_are_not_protected() -> None:
    paths = ["src/yosefactory/app.py", "tests/test_app.py", "docs/justfile.md", "src/config/x.py", "justfile"]
    assert touched(paths) == ("justfile",)


def test_review_diff_never_runs_repository_diff_drivers(repo: Path, tmp_path: Path) -> None:
    script = tmp_path / "diff-driver"
    script.write_text(f"#!/bin/sh\ntouch {tmp_path}/executed\n")
    script.chmod(0o755)
    _git(repo, "config", "diff.external", str(script))
    (repo / "a.txt").write_text("two")
    assert "+two" in _diff(repo, "HEAD")
    assert not (tmp_path / "executed").exists()
