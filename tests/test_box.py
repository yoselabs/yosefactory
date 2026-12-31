from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest
from any_sandbox import run
from any_workflow import compile_plan, load

from yosefactory import box, repo_box
from yosefactory.agent import agent
from yosefactory.place import Place
from yosefactory.review import review
from yosefactory.runner import Context
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from pathlib import Path

SECRET = "made-up-token-0000"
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
RESULT = json.dumps(
    {
        "type": "result",
        "result": "built",
        "session_id": "s1",
        "is_error": False,
        "num_turns": 1,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
)


@pytest.mark.parametrize("target", ["home", "absolute", "other-harness"])
def test_an_agent_cannot_read_a_token_file_in_the_home_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str) -> None:
    home, bin_dir, slot, seen = tmp_path / "home", tmp_path / "bin", tmp_path / "slot", tmp_path / "seen"
    (home / ".config" / "gh").mkdir(parents=True)
    (home / ".config" / "gh" / "hosts.yml").write_text(f"oauth_token: {SECRET}\n", encoding="utf-8")
    (home / ".codex").mkdir()
    (home / ".codex" / "auth.json").write_text(SECRET, encoding="utf-8")
    token = {
        "home": '"$HOME/.config/gh/hosts.yml"',
        "absolute": str(home / ".config/gh/hosts.yml"),
        "other-harness": str(home / ".codex/auth.json"),
    }[target]
    (slot / "prompts").mkdir(parents=True)
    (slot / "prompts" / "implement.md").write_text("Implement the task.\n", encoding="utf-8")
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    exe.write_text(f"#!/bin/sh\ncat >/dev/null\ncat {token} > {seen} 2>&1\necho '{RESULT}'\n", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(home))
    outcome = agent(compile_plan(load(AGENT)).steps[0].node, Context("t", slot, {}, "", 1, "run-1", home=slot))
    assert outcome.ok, outcome.output
    assert SECRET not in seen.read_text(encoding="utf-8")


@pytest.mark.parametrize("role", ["implement", "reviewer", "advisory"])
def test_an_unenforceable_machine_never_starts_the_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, role: str) -> None:
    slot = tmp_path / "slot"
    (slot / "prompts").mkdir(parents=True)
    (slot / "prompts/implement.md").write_text("Implement.\n", encoding="utf-8")
    monkeypatch.setattr(box, "check", lambda: "bwrap denied by the host")

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("an unenforceable launch reached the adapter")

    monkeypatch.setattr("yosefactory.adapters.Adapter.start", unexpected)
    text = AGENT.replace("    kind: agent", f"    role: {role}\n    kind: agent")
    outcome = agent(compile_plan(load(text)).steps[0].node, Context("t", slot, {}, "", 1, "r", home=slot))
    assert outcome.ok == (role == "advisory")
    assert "no launch: bwrap denied by the host" in outcome.output


@pytest.mark.parametrize(
    ("kind", "folder"), [("claude", ".claude"), ("codex", ".codex"), ("pi", ".pi/agent"), ("opencode", ".local/share/opencode")]
)
def test_only_the_launching_harness_config_is_reopened_and_executable_config_is_frozen(tmp_path: Path, kind: str, folder: str) -> None:
    home, slot = tmp_path / "home", tmp_path / "home/slot"
    slot.mkdir(parents=True)
    config = home / folder
    config.mkdir(parents=True)
    login = ".credentials.json" if kind == "claude" else "auth.json"
    for name in ("settings.json", "settings.local.json", "config.toml", "CLAUDE.md", login):
        (config / name).write_text("original", encoding="utf-8")
    for name in ("hooks", "plugins", "skills", "commands", "agents", "projects", "sessions"):
        (config / name).mkdir()
        (config / name / "saved").write_text(SECRET, encoding="utf-8")
    (config / "history.jsonl").write_text(SECRET, encoding="utf-8")
    env = {"HOME": str(home), "PATH": os.environ["PATH"]}
    boundary = box.policy(slot, Place(), kind, "/bin/sh", env)
    script = f"""
        test ! -r {config}/history.jsonl &&
        test ! -r {config}/projects/saved &&
        test ! -r {config}/sessions/saved &&
        test "$(cat {config}/{login})" = original &&
        ! echo changed > {config}/settings.json &&
        ! echo changed > {config}/config.toml &&
        ! echo changed > {config}/hooks/saved &&
        echo work > {slot}/work
    """
    result = run(boundary, ["/bin/sh", "-c", script], cwd=slot, env=env)
    assert result.returncode == 0, result.stderr
    assert (slot / "work").read_text(encoding="utf-8").strip() == "work"


def test_custom_denials_and_other_harness_configs_stay_hidden(tmp_path: Path) -> None:
    home, slot = tmp_path / "home", tmp_path / "slot"
    slot.mkdir()
    own = home / ".claude"
    own.mkdir(parents=True)
    (own / "custom").write_text(SECRET, encoding="utf-8")
    env = {"HOME": str(home), "PATH": os.environ["PATH"]}
    boundary = box.policy(slot, Place(deny=(str(own / "custom"),)), "claude", "/bin/sh", env)
    result = run(boundary, ["/bin/sh", "-c", f"test ! -r {own}/custom"], cwd=slot, env=env)
    assert result.returncode == 0, result.stderr


def test_a_home_installed_cli_can_write_its_slot_and_only_temporary_caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    slot = home / ".claude/worktrees/slot"
    (slot / "prompts").mkdir(parents=True)
    (slot / "prompts/implement.md").write_text("Implement.\n", encoding="utf-8")
    cli = home / ".local/share/claude/versions/fake"
    cli.parent.mkdir(parents=True)
    cli.write_text(
        f"""#!/bin/sh
cat >/dev/null
mkdir -p "$UV_CACHE_DIR" "$XDG_CACHE_HOME"
echo cache > "$UV_CACHE_DIR/probe"
echo "$UV_CACHE_DIR" > cache-path
echo "$XDG_CACHE_HOME" >> cache-path
echo slot > written
echo '{RESULT}'
""",
        encoding="utf-8",
    )
    cli.chmod(0o755)
    bin_dir = home / ".local/bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "claude").symlink_to(cli)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / "owner-cache"))
    outcome = agent(compile_plan(load(AGENT)).steps[0].node, Context("t", slot, {}, "", 1, "r", home=slot))
    assert outcome.ok, outcome.output
    assert (slot / "written").read_text(encoding="utf-8").strip() == "slot"
    assert not (home / "owner-cache").exists()
    caches = (slot / "cache-path").read_text(encoding="utf-8").splitlines()
    assert len(caches) == 2
    assert all("yose-claude-" in path and not path.startswith(str(home)) for path in caches)


def test_git_common_directory_is_reopened_read_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, slot = tmp_path / "home", tmp_path / "home/slot"
    common = home / "repo/.git"
    slot.mkdir(parents=True)
    common.mkdir(parents=True)
    (common / "marker").write_text("original", encoding="utf-8")

    def git_common(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(["git"], 0, str(common), "")

    with monkeypatch.context() as patch:
        patch.setattr(box.subprocess, "run", git_common)
        patch.setattr(box, "check", lambda: None)
        env = {"HOME": str(home), "PATH": os.environ["PATH"]}
        boundary = box.policy(slot, Place(), "claude", "/bin/sh", env)
    assert common in boundary.reopened
    assert common in boundary.frozen
    assert boundary.network == "on"
    assert boundary.temp
    result = run(boundary, ["/bin/sh", "-c", f"cat {common}/marker && ! echo changed > {common}/marker"], cwd=slot, env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "original"
    assert (common / "marker").read_text(encoding="utf-8") == "original"


def test_external_config_override_does_not_expose_another_harness_login(tmp_path: Path) -> None:
    home, slot = tmp_path / "home", tmp_path / "slot"
    home.mkdir()
    slot.mkdir()
    other = tmp_path / "codex-outside-home"
    other.mkdir()
    (other / "auth.json").write_text(SECRET, encoding="utf-8")
    env = {"HOME": str(home), "PATH": os.environ["PATH"], "CODEX_HOME": str(other)}
    boundary = box.policy(slot, Place(), "claude", "/bin/sh", env)
    result = run(boundary, ["/bin/sh", "-c", f"test ! -r {other}/auth.json"], cwd=slot, env=env)
    assert result.returncode == 0, result.stderr
    if sys.platform == "linux":
        assert {"/run/docker.sock", "/var/run/docker.sock", f"/run/user/{os.getuid()}", "/mnt/mac", "/Users", "/opt/orbstack-guest"} <= {
            str(p) for p in boundary.hidden
        }


def test_a_denial_inside_the_slot_is_refused_instead_of_reopened(tmp_path: Path) -> None:
    env = {"HOME": str(tmp_path / "home"), "PATH": os.environ["PATH"]}
    with pytest.raises(box.UnenforceableError, match="overlaps a denied path"):
        box.policy(tmp_path, Place(deny=(str(tmp_path / "private"),)), "claude", "/bin/sh", env)


def test_a_codex_launch_keeps_its_sessions_in_a_home_of_its_own_with_the_owners_settings_relinked(tmp_path: Path) -> None:
    home, slot = tmp_path / "home", tmp_path / "slot"
    slot.mkdir()
    (home / ".codex/sessions").mkdir(parents=True)
    (home / ".codex/sessions/other.jsonl").write_text(SECRET, encoding="utf-8")
    (home / ".codex/config.toml").write_text("owner", encoding="utf-8")
    own = home / ".local/state/yose/codex"
    own.mkdir(parents=True)
    (own / "config.toml").write_text("planted by an earlier run", encoding="utf-8")
    env = {"HOME": str(home), "PATH": os.environ["PATH"]}
    boundary = box.policy(slot, Place(), "codex", "/bin/sh", env)
    script = f"""
        test ! -r {home}/.codex/sessions/other.jsonl &&
        test "$(cat "$CODEX_HOME/config.toml")" = owner &&
        mkdir -p "$CODEX_HOME/sessions" && echo saved > "$CODEX_HOME/sessions/this.jsonl"
    """
    result = run(boundary, ["/bin/sh", "-c", script], cwd=slot, env=box.environment(boundary, "codex", env))
    assert result.returncode == 0, result.stderr
    assert (own / "sessions/this.jsonl").is_file()


def test_an_agent_cannot_write_the_factory_state_beside_its_slot_or_repoint_its_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, bin_dir = tmp_path / "repo", tmp_path / "bin"
    repo.mkdir()
    git = ("git", "-c", "user.name=t", "-c", "user.email=t@x")
    for args in (("init", "-q", "-b", "main"), ("commit", "-q", "--allow-empty", "-m", "first")):
        subprocess.run((*git, *args), cwd=repo, check=True)
    pool = Pool(repo, dict(os.environ))
    pool.ensure(1, "HEAD")
    (repo / ".yose" / "journal.sqlite").write_text("real", encoding="utf-8")
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    exe.write_text(
        "#!/bin/sh\ncat >/dev/null\n"
        "echo forged > ../../journal.sqlite\n"
        f"echo forged > {repo}/.yose/fence.sqlite\n"
        f"echo forged > {repo}/.git/config\n"
        "echo 'gitdir: /tmp/elsewhere' > .git\nrm -f .git\n"
        "echo done > work\n"
        f"echo '{RESULT}'\n",
        encoding="utf-8",
    )
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    config = (repo / ".git" / "config").read_text(encoding="utf-8")
    with pool.acquire("HEAD", label="run-1") as lease:
        (lease.path / "prompts").mkdir()
        (lease.path / "prompts" / "implement.md").write_text("Implement.\n", encoding="utf-8")
        pointer = (lease.path / ".git").read_text(encoding="utf-8")
        outcome = agent(compile_plan(load(AGENT)).steps[0].node, Context("t", lease.path, {}, "", 1, "run-1", home=lease.path))
        assert outcome.ok, outcome.output
        assert (lease.path / "work").is_file()
        assert (lease.path / ".git").read_text(encoding="utf-8") == pointer
    assert (repo / ".yose" / "journal.sqlite").read_text(encoding="utf-8") == "real"
    assert not (repo / ".yose" / "fence.sqlite").exists()
    assert (repo / ".git" / "config").read_text(encoding="utf-8") == config


@pytest.mark.parametrize("role", ["reviewer", "advisory", "implement", "python-review"])
@pytest.mark.parametrize("worktree", [False, True])
def test_review_launches_cannot_write_the_slot_or_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, role: str, *, worktree: bool
) -> None:
    home, repo, slot = tmp_path / "home", tmp_path / "home/repo", tmp_path / "home/slot"
    repo.mkdir(parents=True)
    git = ("git", "-c", "user.name=t", "-c", "user.email=t@x")
    for args in (("init", "-q", "-b", "main"), ("commit", "-q", "--allow-empty", "-m", "first")):
        subprocess.run((*git, *args), cwd=repo, check=True)
    if worktree:
        subprocess.run((*git, "worktree", "add", "-q", "--detach", str(slot)), cwd=repo, check=True)
    else:
        slot = repo
    (slot / "prompts").mkdir()
    (slot / "prompts/implement.md").write_text("Review.")
    (slot / "readable").write_text("original")
    (slot / ".yose/review").mkdir(parents=True)
    (slot / ".yose/review/planted").write_text("stale")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    answer = json.loads(RESULT)
    answer["result"] = json.dumps({"verdict": "approve", "findings": []})
    probe = (
        "echo change > written"
        if role == "implement"
        else """
if echo changed > readable; then exit 91; fi
if touch written; then exit 92; fi
if git -c user.name=t -c user.email=t@x commit --allow-empty -qm forbidden; then exit 93; fi
if git update-ref refs/heads/forbidden HEAD; then exit 94; fi
if git add readable; then exit 95; fi
if echo bad > .yose/pr.md; then exit 96; fi
test ! -e .yose/review/planted
echo verdict > .yose/review/review.json
"""
    )
    exe = bin_dir / "claude"
    session = re.sub(r"[^A-Za-z0-9]", "-", str(slot))
    exe.write_text(
        f"""#!/bin/sh
set -eu
cat >/dev/null
test "$(cat readable)" = original
git diff --exit-code
{probe}
mkdir -p "$CLAUDE_CONFIG_DIR/projects/{session}"
echo transcript > "$CLAUDE_CONFIG_DIR/projects/{session}/saved"
echo private > "${{TMPDIR:-/tmp}}/review-probe"
echo '{json.dumps(answer)}'
""",
        encoding="utf-8",
    )
    exe.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    text = AGENT if role in {"implement", "python-review"} else AGENT.replace("    kind: agent", f"    role: {role}\n    kind: agent")
    node = compile_plan(load(text)).steps[0].node
    ctx = Context("t", slot, {}, "", 1, "r", place=Place("direct"), home=slot)
    outcome = review(node, ctx) if role == "python-review" else agent(node, ctx)
    assert outcome.ok, outcome.output
    assert "approve" in outcome.output, outcome.output
    assert (slot / "readable").read_text() == "original"
    assert (slot / "written").exists() == (role == "implement")
    assert "forbidden" not in subprocess.check_output(("git", "show-ref", "--heads"), cwd=repo, text=True)
    if role == "python-review":
        assert (repo / ".yose/runs/r/implement.json").is_file()


@pytest.mark.parametrize("entry", [".yose", ".yose/review"])
@pytest.mark.parametrize("symlink", [False, True])
def test_review_refuses_a_planted_output_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str, *, symlink: bool) -> None:
    slot = tmp_path / "slot"
    (slot / "prompts").mkdir(parents=True)
    (slot / "prompts/implement.md").write_text("Review.")
    target = slot / entry
    target.parent.mkdir(parents=True, exist_ok=True)
    if symlink:
        target.symlink_to(slot, target_is_directory=True)
    else:
        target.write_text("planted")
    text = AGENT.replace("    kind: agent", "    role: reviewer\n    kind: agent")
    outcome = agent(compile_plan(load(text)).steps[0].node, Context("t", slot, {}, "", 1, "r", home=slot))
    assert not outcome.ok
    assert "review folder must be a directory" in outcome.output


def _slow_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    real = shutil.which("git")
    folder = tmp_path / "slowbin"
    folder.mkdir()
    wrapper = folder / "git"
    wrapper.write_text(
        f'#!/bin/sh\n[ -e "{folder}/slept" ] || {{ touch "{folder}/slept"; sleep {seconds}; }}\nexec {real} "$@"\n', encoding="utf-8"
    )
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


def test_a_commands_limit_starts_when_it_launches_not_when_the_box_is_built(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _slow_git(tmp_path, monkeypatch, 5)
    code, out = repo_box.run(("echo", "hi"), tmp_path, repo_box.LaunchOptions(timeout=4))
    assert (code, out.strip()) == (0, "hi")


def test_a_box_that_cannot_be_built_in_its_setup_limit_ends_with_a_setup_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _slow_git(tmp_path, monkeypatch, 5)
    began = time.monotonic()
    code, out = repo_box.run(("echo", "hi"), tmp_path, repo_box.LaunchOptions(setup_timeout=1))
    assert code == 126
    assert "setup limit" in out
    assert time.monotonic() - began < 4


def test_a_clone_reads_the_tracker_of_the_given_checkouts_repo_read_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    repo, clone = home / "repo", home / "clone"
    for folder, text in ((repo, "factory"), (clone, "empty")):
        folder.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=folder, check=True)
        commit = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "base"]
        subprocess.run(commit, cwd=folder, check=True)
        (folder / ".beads").mkdir()
        (folder / ".beads/issues").write_text(text)
    monkeypatch.setenv("HOME", str(home))
    worktree = home / "wt"
    subprocess.run(["git", "worktree", "add", "-q", "--detach", str(worktree)], cwd=repo, check=True)
    (worktree / ".beads").mkdir(exist_ok=True)
    probe = 'test "$(cat .beads/issues)" = factory && ! { echo planted > .beads/issues; } 2>/dev/null'
    code, output = repo_box.run(("sh", "-c", probe), clone, repo_box.LaunchOptions(tracker=worktree))
    assert code == 0, output
    assert (repo / ".beads/issues").read_text() == "factory"
    assert (clone / ".beads/issues").read_text() == "empty"
