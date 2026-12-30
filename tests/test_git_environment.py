from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from yosefactory import proc, review, verify
from yosefactory.app import make_lander
from yosefactory.case import CaptureOptions, RestoreOptions, capture, restore
from yosefactory.case import case_git as _git
from yosefactory.case import isolate_checkout as _isolate
from yosefactory.git_env import for_repo
from yosefactory.onboard.run import onboard_git
from yosefactory.unity.repo import run_git as unity_run

ROOT = Path(__file__).resolve().parents[1]


def git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    argv = ("git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args)
    return subprocess.run(argv, cwd=repo, env=env, check=True, capture_output=True, text=True).stdout.strip()


def repository(path: Path) -> Path:
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / "uv.lock").write_text(path.name, encoding="utf-8")
    git(path, "add", ".")
    git(path, "commit", "-qm", "seed")
    return path


def snapshot_tree(repo: Path) -> dict[str, bytes]:
    return {str(p.relative_to(repo)): p.read_bytes() for p in (repo / ".git").rglob("*") if p.is_file()}


@pytest.mark.parametrize("variable", ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"])
def test_conftest_cleans_hook_environment_before_collection(tmp_path: Path, variable: str) -> None:
    decoy = repository(tmp_path / "decoy")
    before = snapshot_tree(decoy)
    suite = tmp_path / "suite"
    suite.mkdir()
    shutil.copyfile(ROOT / "tests/conftest.py", suite / "conftest.py")
    (suite / "test_probe.py").write_text(
        "import os, subprocess\n"
        "names = subprocess.check_output(['git', 'rev-parse', '--local-env-vars'], text=True).split()\n"
        "assert not set(names) & os.environ.keys()\n"
        "def test_write(tmp_path):\n"
        "    for args in [('init', '-q'), ('config', 'core.bare', 'false'), ('config', 'user.name', 'probe')]:\n"
        "        subprocess.run(['git', *args], cwd=tmp_path, check=True)\n",
        encoding="utf-8",
    )
    targets = {"GIT_DIR": decoy / ".git", "GIT_WORK_TREE": decoy, "GIT_INDEX_FILE": decoy / ".git/index"}
    assert (decoy / ".git/objects").is_dir()
    env = {**os.environ, variable: str(targets[variable]), "PYTEST_ADDOPTS": ""}
    result = subprocess.run(
        (sys.executable, "-m", "pytest", "-q", "-c", str(ROOT / "pyproject.toml"), str(suite)),
        cwd=suite,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert snapshot_tree(decoy) == before
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("variable", ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"])
def test_trial_ignores_hook_location(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variable: str) -> None:
    repo, decoy = repository(tmp_path / "repo"), repository(tmp_path / "decoy")
    before = snapshot_tree(decoy)
    targets = {"GIT_DIR": decoy / ".git", "GIT_WORK_TREE": decoy, "GIT_INDEX_FILE": decoy / ".git/index"}
    monkeypatch.setenv(variable, str(targets[variable]))
    case = capture(repo, "main", "task", CaptureOptions(root=tmp_path / "cases"))
    assert case.base == git(repo, "rev-parse", "HEAD")
    lease, _ = restore(repo, case, RestoreOptions(label="test", root=tmp_path / "cases", run=lambda *_: (0, "")))
    lease.release()
    assert snapshot_tree(decoy) == before


@pytest.mark.parametrize("redirect", ["gitdir-file", "symlink", "commondir"])
def test_trial_refuses_external_git_directory_before_writing(tmp_path: Path, redirect: str) -> None:
    repo, decoy = repository(tmp_path / "repo"), repository(tmp_path / "decoy")
    before = snapshot_tree(decoy)
    case = capture(repo, "main", "task", CaptureOptions(root=tmp_path / "cases"))
    slot = tmp_path / "slot"
    if redirect == "commondir":
        repository(slot)
        (slot / ".git/commondir").write_text(str(decoy / ".git"), encoding="utf-8")
    else:
        slot.mkdir()
        if redirect == "symlink":
            (slot / ".git").symlink_to(decoy / ".git", target_is_directory=True)
        else:
            (slot / ".git").write_text(f"gitdir: {decoy / '.git'}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"trial slot.*own.*git"):
        _isolate(repo, case, slot, _git)
    assert snapshot_tree(decoy) == before


@pytest.mark.parametrize("site", ["review", "verify", "onboard", "unity", "proc"])
def test_git_entrypoints_select_the_requested_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, site: str) -> None:
    repo, decoy = repository(tmp_path / "repo"), repository(tmp_path / "decoy")
    before = snapshot_tree(decoy)
    monkeypatch.setenv("GIT_DIR", str(decoy / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(decoy))
    monkeypatch.setenv("GIT_INDEX_FILE", str(decoy / ".git/index"))
    args = ("config", "yose.locationtest", "selected-folder")
    if site == "review":
        review.git_command(repo, *args)
    elif site == "verify":
        verify.git_command(repo, *args, check=True)
    elif site == "onboard":
        onboard_git(args, repo, os.environ)
    elif site == "unity":
        assert unity_run(("git", *args), repo)[0] == 0
    else:
        assert proc.run(("git", *args), repo, env=os.environ)[0] == 0
    assert git(repo, "config", "yose.locationtest") == "selected-folder"
    assert snapshot_tree(decoy) == before


def test_lander_configures_ssh_after_removing_hook_variables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, decoy = repository(tmp_path / "repo"), repository(tmp_path / "decoy")
    before = snapshot_tree(decoy)
    monkeypatch.setenv("GIT_DIR", str(decoy / ".git"))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.bare")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")
    monkeypatch.setenv("YOSE_LAND_SSH_KEY", str(tmp_path / "unused-key"))
    lander = make_lander(str(repo))
    assert "GIT_DIR" not in lander.ambient
    assert "url.git@github.com:.pushInsteadOf" in lander.ambient.values()
    assert "core.bare" not in lander.ambient.values()
    assert "unused-key" in lander.ambient["GIT_SSH_COMMAND"]
    assert snapshot_tree(decoy) == before


def test_every_reported_local_variable_is_removed_without_mutating_ambient() -> None:
    names = subprocess.check_output(("git", "rev-parse", "--local-env-vars"), text=True).split()
    ambient = {**dict.fromkeys(names, "discard"), "PATH": os.environ["PATH"], "GIT_AUTHOR_NAME": "keep"}
    cleaned = for_repo(ambient)
    assert cleaned["PATH"] == os.environ["PATH"]
    assert cleaned["GIT_AUTHOR_NAME"] == "keep"
    assert not (set(names) - {"GIT_CONFIG_COUNT"}) & cleaned.keys()
    pairs = {cleaned[f"GIT_CONFIG_KEY_{i}"]: cleaned[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(cleaned["GIT_CONFIG_COUNT"]))}
    assert pairs == {
        "core.fsmonitor": "false",
        "core.hooksPath": "/dev/null",
        "diff.ignoreSubmodules": "dirty",
    }
    assert set(names) <= ambient.keys()


@pytest.mark.parametrize("redirect_after", ["fetch", "checkout", "reset", "clean", "for-each-ref", "update-ref", "reflog"])
def test_trial_rechecks_repository_before_each_destructive_stage(tmp_path: Path, redirect_after: str) -> None:
    repo, decoy = repository(tmp_path / "repo"), repository(tmp_path / "decoy")
    before = snapshot_tree(decoy)
    case = capture(repo, "main", "task", CaptureOptions(root=tmp_path / "cases"))
    slot = repository(tmp_path / "slot")

    def redirected(args: tuple[str, ...], cwd: Path) -> str:
        out = _git(args, cwd)
        if args[0] == redirect_after:
            (slot / ".git").rename(slot / "original-git")
            (slot / ".git").write_text(f"gitdir: {decoy / '.git'}\n", encoding="utf-8")
        return out

    with pytest.raises(ValueError, match=r"trial slot.*own.*git"):
        _isolate(repo, case, slot, redirected)
    assert snapshot_tree(decoy) == before


def test_unboxed_git_disables_nested_repository_hooks_and_fsmonitor(tmp_path: Path) -> None:
    nested = repository(tmp_path / "nested")
    marker = tmp_path / "executed"
    script = tmp_path / "bad-hook"
    script.write_text(f"#!/bin/sh\ntouch {marker}\n")
    script.chmod(0o755)
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "pre-commit").symlink_to(script)
    git(nested, "config", "core.hooksPath", str(hooks))
    git(nested, "config", "core.fsmonitor", str(script))
    code, output = proc.run(("git", "status", "--porcelain"), nested)
    assert code == 0, output
    code, output = proc.run(("git", "-c", "user.name=t", "-c", "user.email=t@x", "commit", "--allow-empty", "-qm", "safe"), nested)
    assert code == 0, output
    assert not marker.exists()
