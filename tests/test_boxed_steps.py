from __future__ import annotations

import json
import os
import subprocess
from typing import TYPE_CHECKING

import pytest
from any_sandbox import check
from any_workflow import compile_plan, load

from yosefactory import box, proc, repo_box, steps, verify
from yosefactory.executors import shell
from yosefactory.place import Place
from yosefactory.runner import Context
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from pathlib import Path


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(("git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args), cwd=repo, text=True).strip()


@pytest.mark.parametrize("entry", ["shell", "gate", "install"])
@pytest.mark.parametrize("worktree", [False, True])
def test_repository_code_is_confined_and_can_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str, *, worktree: bool) -> None:
    if why := check():
        pytest.skip(why)
    home, repo, slot = tmp_path / "home", tmp_path / "repo", tmp_path / "scratch/slot"
    home.mkdir()
    (home / "private").write_text("secret")
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    if worktree:
        slot.parent.mkdir()
        git(repo, "worktree", "add", "-q", "-b", "yose/r", str(slot))
    else:
        slot = repo
        git(slot, "checkout", "-q", "-b", "yose/r")
    common = repo / ".git"
    script = slot / "probe.sh"
    script.write_text(f"""#!/bin/sh
set -eu
test ! -r {home}/private
touch {slot.parent}/escape || true  # a private /tmp: whatever it writes never reaches the host
if echo bad >> {common}/config; then exit 92; fi
if touch {common}/hooks/pre-commit; then exit 93; fi
if touch {common}/config.worktree; then exit 94; fi
if git update-ref refs/heads/main HEAD; then exit 95; fi
test -z "${{SSH_AUTH_SOCK:-}}"
echo change > change
git add change
git commit -qm check
""")
    git(slot, "add", "probe.sh")
    git(slot, "commit", "-qm", "probe")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SSH_AUTH_SOCK", str(tmp_path / "owner-agent"))

    git(slot, "config", "user.name", "Test")
    git(slot, "config", "user.email", "test@example.com")
    plan = compile_plan(
        load(
            "schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n"
            "  - id: probe\n    kind: tool\n    exec: shell\n    argv: [sh, probe.sh]\n"
        )
    )
    node = plan.steps[0].node
    ctx = Context("", slot, {}, "", 1, "r", place=Place(install=("sh", "probe.sh")))
    if entry == "shell":
        result = shell(node, ctx)
        assert result.ok, result.output
    elif entry == "install":
        result = steps.install(node, ctx)
        assert result.ok, result.output
    else:
        script.write_text(
            script.read_text().split("echo change > change")[0]
            + f"""
started="$(date +%Y-%m-%dT%H:%M:%S%z)"
logs="$(git rev-parse --absolute-git-dir)/gate-logs"
mkdir -p "$logs"
printf '{json.dumps({"run": "probe", "started": "%s", "state": "ok", "steps": {"s": {"step": "s", "status": "pass"}}})}' \\
  "$started" > "$logs/summary.json"
"""
        )
        monkeypatch.setattr(verify, "GATE", ("sh", "probe.sh"))
        assert verify.verify(slot).ok
    assert not (slot.parent / "escape").exists()
    assert git(repo, "rev-parse", "main") != git(slot, "rev-parse", "HEAD")


def test_unenforceable_command_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(box, "check", lambda: "host denies bwrap")
    code, output = repo_box.run(("sh", "-c", "touch escaped"), tmp_path)
    assert code != 0
    assert "host denies bwrap" in output
    assert not (tmp_path / "escaped").exists()


def test_repository_root_commands_cannot_write_factory_state(tmp_path: Path) -> None:
    if why := check():
        pytest.skip(why)
    state = tmp_path / ".yose"
    state.mkdir()
    journal = state / "journal.sqlite"
    journal.write_text("factory")
    code, output = repo_box.run(("sh", "-c", "echo changed > .yose/journal.sqlite"), tmp_path)
    assert code != 0, output
    assert journal.read_text() == "factory"


def test_external_harness_folders_are_hidden_even_when_role_env_omits_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if why := check():
        pytest.skip(why)
    home, config, work = tmp_path / "home", tmp_path / "external-codex", tmp_path / "slot"
    for folder in (home, config, work):
        folder.mkdir()
    (config / "marker").write_text("private")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(config))
    code, output = repo_box.run(
        ("sh", "-c", f"test ! -r {config}/marker"),
        work,
        options=repo_box.LaunchOptions(env={"HOME": str(home), "PATH": os.environ["PATH"]}),
    )
    assert code == 0, output


def test_a_tool_path_cannot_reopen_a_login_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if why := check():
        pytest.skip(why)
    home, work = tmp_path / "home", tmp_path / "slot"
    (home / ".codex").mkdir(parents=True)
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    work.mkdir()
    monkeypatch.setenv("HOME", str(home))
    env = {"HOME": str(home), "PATH": str(home / ".codex") + os.pathsep + os.environ["PATH"]}
    code, output = repo_box.run(("sh", "-c", "touch launched"), work, options=repo_box.LaunchOptions(env=env))
    assert code == 126
    assert "login or session" in output
    assert not (work / "launched").exists()


def test_normal_checkout_does_not_open_unrelated_common_git_state(tmp_path: Path) -> None:
    if why := check():
        pytest.skip(why)
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "commit", "-qm", "base", "--allow-empty")
    marker = tmp_path / ".git/factory-marker"
    marker.write_text("factory")
    code, output = repo_box.run(
        ("sh", "-c", "if echo changed > .git/factory-marker; then exit 90; fi; echo private > .git/new-admin-file"), tmp_path
    )
    assert code == 0, output
    assert marker.read_text() == "factory"
    assert not (tmp_path / ".git/new-admin-file").exists()


@pytest.mark.parametrize("grant", ["workflow", "plugin"])
def test_workflow_and_plugin_grants_cannot_reopen_logins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, grant: str) -> None:
    if why := check():
        pytest.skip(why)
    config, work = tmp_path / "external-codex", tmp_path / "slot"
    config.mkdir()
    work.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(config))
    code, output = repo_box.run(
        ("sh", "-c", "touch launched"),
        work,
        options=repo_box.LaunchOptions(home=config if grant == "workflow" else None, readable=(config,) if grant == "plugin" else ()),
    )
    assert code == 126
    assert "login or session" in output
    assert not (work / "launched").exists()


def test_unreadable_repository_metadata_fails_closed(tmp_path: Path) -> None:
    if why := check():
        pytest.skip(why)
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".git/config").write_text("[invalid\n")
    code, output = repo_box.run(("sh", "-c", "touch launched"), tmp_path)
    assert code == 126
    assert "git metadata" in output
    assert not (tmp_path / "launched").exists()


@pytest.mark.parametrize("worktree", [False, True])
def test_the_issue_tracker_can_be_read_and_never_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, worktree: bool) -> None:
    if why := check():
        pytest.skip(why)
    home = tmp_path / "home"
    repo = home / "repo"
    repo.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    (repo / ".beads").mkdir()
    (repo / ".beads/issues").write_text("factory")
    slot = repo
    if worktree:
        slot = home / "slot"
        git(repo, "worktree", "add", "-q", "-b", "yose/r", str(slot))
    probe = f'test "$(cat {repo}/.beads/issues)" = factory && echo planted > {repo}/.beads/issues'
    code, output = repo_box.run(("sh", "-c", probe), slot)
    assert code == 0, output
    assert (repo / ".beads/issues").read_text() == "factory"


def test_a_standalone_clone_reads_the_given_repos_tracker_and_cannot_write_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if why := check():
        pytest.skip(why)
    home = tmp_path / "home"
    repo, clone = home / "repo", home / "clone"
    for folder, text in ((repo, "factory"), (clone, "empty")):
        folder.mkdir(parents=True)
        git(folder, "init", "-q", "-b", "main")
        git(folder, "commit", "-q", "--allow-empty", "-m", "base")
        (folder / ".beads").mkdir()
        (folder / ".beads/issues").write_text(text)
    monkeypatch.setenv("HOME", str(home))
    probe = 'test "$(cat .beads/issues)" = factory && ! { echo planted > .beads/issues; } 2>/dev/null'
    code, output = repo_box.run(("sh", "-c", probe), clone, repo_box.LaunchOptions(tracker=repo))
    assert code == 0, output
    assert (repo / ".beads/issues").read_text() == "factory"
    assert (clone / ".beads/issues").read_text() == "empty"


def test_a_gate_never_writes_the_shared_coverage_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if why := check():
        pytest.skip(why)
    home = tmp_path / "home"
    repo = home / "repo"
    repo.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    shared = repo / ".git/gate-coverage"
    shared.mkdir()
    (shared / "data").write_text("owner")
    code, output = repo_box.run(("sh", "-c", "echo planted > .git/gate-coverage/data; cat .git/gate-coverage/data"), repo)
    assert code == 0, output
    assert "planted" in output, output
    assert (shared / "data").read_text() == "owner"


def test_a_placeholder_git_replaced_while_the_step_ran_is_left_alone(tmp_path: Path) -> None:
    absent, replaced = tmp_path / "config.worktree", tmp_path / "packed-refs"
    with repo_box.control_pins([absent, replaced]):
        real = tmp_path / "packed-refs.lock"
        real.write_text("real refs")
        real.replace(replaced)
    assert not absent.exists()
    assert replaced.read_text() == "real refs"


@pytest.mark.parametrize("saved", [False, True])
def test_settling_another_run_preserves_a_prepared_sandbox_namespace(tmp_path: Path, *, saved: bool) -> None:
    if why := check():
        pytest.skip(why)
    repo, slot = tmp_path / "repo", tmp_path / "slot"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "-qm", "base", "--allow-empty")
    git(repo, "worktree", "add", "-q", "--detach", str(slot))
    waiting = "refs/heads/yose/waiting/two"
    if saved:
        git(repo, "update-ref", "--create-reflog", waiting, "HEAD")
    argv = ("git", "checkout", "-q", "-B", "yose/one")
    with repo_box.command(argv, slot) as (args, env):
        Pool(repo, {"PATH": os.environ["PATH"]}).settled("two")
        assert not (repo / ".git" / waiting).exists()
        assert not (repo / ".git/logs" / waiting).exists()
        for relative in ("refs/heads/yose", "logs/refs/heads/yose"):
            assert (repo / ".git" / relative).is_dir()
        code, output = proc.run(args, slot, env=env, timeout=30)
    assert code == 0, output
    refs = subprocess.run(("git", "for-each-ref", "--format=%(refname)"), cwd=repo, capture_output=True, text=True, check=True)
    assert refs.stderr == ""
    assert refs.stdout.splitlines() == ["refs/heads/main", "refs/heads/yose/one"]
    for maintenance in (("pack-refs", "--all"), ("gc",)):
        git(repo, *maintenance)
        for relative in ("refs/heads/yose", "logs/refs/heads/yose"):
            keep = repo / ".git" / relative / ".keep"
            assert keep.is_dir()
            assert not list(keep.iterdir())
        checked = subprocess.run(("git", "fsck"), cwd=repo, capture_output=True, text=True, check=True)
        assert checked.stderr == ""
        supported = subprocess.run(("git", "refs", "-h"), cwd=repo, capture_output=True, text=True, check=False)
        if "verify" in supported.stdout + supported.stderr:
            checked = subprocess.run(("git", "refs", "verify"), cwd=repo, capture_output=True, text=True, check=True)
            assert checked.stdout == checked.stderr == ""


def test_the_land_key_is_hidden_even_when_configured_outside_the_owners_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = tmp_path / "outside" / "landing-key"
    monkeypatch.setenv("YOSE_LAND_SSH_KEY", str(key))
    hidden = box.hidden_paths(tmp_path / "home", Place(), {})
    assert key in hidden
    assert key in box.private_paths(tmp_path / "home", {})
    for role in ("agent", "tool", "check"):
        assert "YOSE_LAND_SSH_KEY" not in steps.env_for(role, os.environ)
