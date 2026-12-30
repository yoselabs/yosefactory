"""Publishing trusts receipts and main-repository data, never slot executable configuration."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from any_workflow import compile_plan, load

from yosefactory.runner import Context
from yosefactory.steps import named

if TYPE_CHECKING:
    from any_workflow import Node

type Publication = tuple[Path, Path, Path, str, Node, Context]


def git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(("git", "-c", "user.name=T", "-c", "user.email=t@x", *args), cwd=cwd, text=True).strip()


@pytest.fixture
def publication(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Publication:
    repo, remote, slot = (tmp_path / s for s in ("main", "remote.git", "slot"))
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "-qm", "base", "--allow-empty")
    base = git(repo, "rev-parse", "HEAD")
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(repo, "config", "remote.origin.url", str(remote))
    git(repo, "worktree", "add", "-qb", "yose/r", str(slot))
    (slot / "code").write_text("verified")
    git(slot, "add", "code")
    git(slot, "commit", "-qm", "verified")
    verified = git(slot, "rev-parse", "HEAD")
    (repo / ".git/info/exclude").write_text(".yose/\n")
    (slot / ".yose").mkdir()
    (slot / ".yose/pr.md").write_text("# Title $(touch injected)\n\nBody `literal`\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(f"""#!{sys.executable}
import json, pathlib, sys
args=sys.argv[1:]
assert '--repo' in args
assert pathlib.Path.cwd() != pathlib.Path({str(slot)!r})
if args[:2] == ['pr','view']: sys.exit(1)
pathlib.Path({str(tmp_path / "gh.json")!r}).write_text(json.dumps(args))
if '--body-file' in args:
    pathlib.Path({str(tmp_path / "pr-body.md")!r}).write_text(pathlib.Path(args[args.index('--body-file') + 1]).read_text())
print('https://example.test/pr/1')
""")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    node = (
        compile_plan(
            load(
                "schema: factory.workflow/2\nname: test\nversion: 1\nnodes:\n"
                "  - id: publish\n    kind: tool\n    exec: python\n"
                "    call: yosefactory.steps:publish test main\n"
            )
        )
        .steps[0]
        .node
    )
    ctx = Context("", slot, {}, "", 1, "r", receipts={"base": base, "verified": verified})
    return repo, remote, slot, verified, node, ctx


def test_only_verified_commit_is_pushed_and_slot_commands_never_run(publication: Publication, tmp_path: Path) -> None:
    _repo, remote, slot, verified, node, ctx = publication
    evil = tmp_path / "evil"
    evil.write_text(f"#!/bin/sh\ntouch {tmp_path}/executed\nexit 1\n")
    evil.chmod(0o755)
    git(slot, "config", "core.hooksPath", str(tmp_path))
    (tmp_path / "pre-push").symlink_to(evil)
    git(slot, "config", "core.sshCommand", str(evil))
    git(slot, "config", f"url.ext::{evil}.insteadOf", str(remote))
    # Another branch is never published, even if it points beyond the verified commit.
    newer = git(slot, "commit-tree", f"{verified}^{{tree}}", "-p", verified, "-m", "unverified")
    git(slot, "branch", "yose/unverified", newer)
    git(slot, "checkout", "-q", "--detach", verified)
    git(slot, "update-ref", "refs/heads/yose/r", newer)
    result = named(node, ctx)
    assert result.ok, result.output
    assert git(remote, "rev-parse", "refs/heads/yose/r") == verified
    assert git(remote, "for-each-ref", "--format=%(refname)") == "refs/heads/yose/r"
    assert not (tmp_path / "executed").exists()
    assert not (slot / "injected").exists()
    assert f"| checked and green | {verified} |" in (tmp_path / "pr-body.md").read_text()
    assert "Body `literal`" in (tmp_path / "pr-body.md").read_text()
    assert "--draft" in (tmp_path / "gh.json").read_text()


@pytest.mark.parametrize("target", ["file", "directory", "huge", "fifo"])
def test_unsafe_report_is_refused(publication: Publication, tmp_path: Path, target: str) -> None:
    _repo, remote, slot, _verified, node, ctx = publication
    report = slot / ".yose/pr.md"
    report.unlink()
    if target == "file":
        report.symlink_to(tmp_path / "outside")
    elif target == "directory":
        report.parent.rmdir()
        report.parent.symlink_to(tmp_path, target_is_directory=True)
    elif target == "huge":
        report.write_bytes(b"x" * (1024 * 1024 + 1))
    else:
        os.mkfifo(report)
    result = named(node, ctx)
    assert not result.ok
    assert not git(remote, "for-each-ref", "--format=%(refname)")


def test_moved_head_is_never_pushed(publication: Publication) -> None:
    _repo, remote, slot, _verified, node, ctx = publication
    git(slot, "commit", "-qm", "after verification", "--allow-empty")
    result = named(node, ctx)
    assert not result.ok and "HEAD" in result.output
    assert not git(remote, "for-each-ref", "--format=%(refname)")


def test_repro_digest_is_checked_before_pushing(publication: Publication) -> None:
    _repo, remote, slot, verified, node, ctx = publication
    gitdir = Path(git(slot, "rev-parse", "--absolute-git-dir"))
    (gitdir / "yose").mkdir()
    (gitdir / "yose/repro.txt").write_text("changed")
    ctx = replace(ctx, receipts={**ctx.receipts, "repro": verified, "repro.txt": "0" * 64})
    result = named(node, ctx)
    assert not result.ok and "repro.txt changed" in result.output
    assert not git(remote, "for-each-ref", "--format=%(refname)")


def test_repeated_publication_finds_the_same_pr(publication: Publication, tmp_path: Path) -> None:
    _repo, _remote, _slot, _verified, node, ctx = publication
    gh = tmp_path / "bin/gh"
    gh.write_text(
        gh.read_text().replace(
            "if args[:2] == ['pr','view']: sys.exit(1)", "if args[:2] == ['pr','view']: print('https://example.test/pr/1'); sys.exit(0)"
        )
    )
    first, again = named(node, ctx), named(node, ctx)
    assert first.ok and again.ok and first.output == again.output
    assert not (tmp_path / "gh.json").exists()  # create was never called


def test_push_failure_output_cannot_leak_url_credentials(publication: Publication) -> None:
    repo, _remote, _slot, _verified, node, ctx = publication
    git(repo, "config", "remote.origin.url", "https://user:made-up-secret@example.test/repo.git")
    result = named(node, ctx)
    assert not result.ok and "made-up-secret" not in result.output
