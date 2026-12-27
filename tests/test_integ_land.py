"""Attempts to break landing. Each test states what SHOULD hold and fails on the current code (fakes only: a local bare origin)."""

from __future__ import annotations

import contextlib
import json
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from git_porcelain import Change
from test_land import ENV, ON, World, _git  # type: ignore[missing-import]  # pytest puts tests/ on the path, the checker does not

from yosefactory.app import Verbs
from yosefactory.github import GhCli
from yosefactory.land import Lander
from yosefactory.land_policy import FACTORY, POLICY_PATH, parse
from yosefactory.protected import PATTERNS, protected

if TYPE_CHECKING:
    from yosefactory.github import PullRequest


ROOT = Path(__file__).resolve().parents[1]


def _rows(world: World) -> list[dict[str, object]]:
    log = world.repo / ".yose" / "land.jsonl"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


# --- 1. Off by default: what an agent in a slot can write (the repository every worktree shares) must not turn landing on ---


@pytest.mark.xfail(strict=False, reason="open finding on the combined branch, see the assessment")
def test_a_replace_ref_in_the_shared_repository_does_not_turn_landing_on(tmp_path: Path) -> None:
    """The policy is read with ``git show <tip>:yose.toml`` in the repository the slots share. A slot is a worktree of it, so an
    agent can run ``git replace``: the target's tip then reads as a commit of the agent's making, with ``enabled = true``."""
    world = World(tmp_path, policy=None)  # the owner never enabled landing
    pr = world.branch("b", {"b.n": "1\n"})
    before = world.main()
    # what an agent can do from its slot, with no push right and no network: twins of the tip and of its own head that carry
    # an enabling policy, put in their place by replace refs, so the change between them still looks like one small file
    _git(world.repo, "fetch", "-q", "origin")
    twins: dict[str, str] = {}
    for real, parents in ((before, ()), (pr.head_sha, ("-p", before))):
        _git(world.repo, "checkout", "-q", "-f", "--detach", real)
        (world.repo / POLICY_PATH).write_text(ON, encoding="utf-8")
        _git(world.repo, "add", POLICY_PATH)
        twins[real] = _git(world.repo, "commit-tree", _git(world.repo, "write-tree"), *parents, "-m", "twin")
    _git(world.repo, "checkout", "-q", "-f", "main")
    for real, twin in twins.items():
        _git(world.repo, "replace", real, twin)

    done = world.lander().land(pr.number, pr.head_sha)

    assert world.main() == before, f"landing was off on main, yet main moved ({done.state})"
    assert done.state == "off"


@pytest.mark.xfail(strict=False, reason="open finding on the combined branch, see the assessment")
def test_a_fetch_url_rewritten_in_the_shared_config_does_not_turn_landing_on(tmp_path: Path) -> None:
    """``origin`` is whatever the shared ``.git/config`` says. An agent points fetches at a repository of its own (whose main is
    the real main plus a commit that enables landing) and leaves pushes on the real one: the lander reads the policy from the
    agent's copy and fast-forwards the real main onto it."""
    world = World(tmp_path, policy=None)
    pr = world.branch("b", {"b.n": "1\n"})
    before = world.main()
    evil = tmp_path / "evil.git"
    _git(tmp_path, "clone", "-q", "--mirror", str(world.origin), str(evil))
    work = tmp_path / "evil-work"
    _git(tmp_path, "clone", "-q", str(evil), str(work))
    (work / POLICY_PATH).write_text(ON, encoding="utf-8")
    _git(work, "add", POLICY_PATH)
    _git(work, "commit", "-qm", "enable landing")
    _git(work, "push", "-q", "origin", "main")
    # the agent's two lines in the config every worktree shares:
    _git(world.repo, "config", "remote.origin.url", str(evil))
    _git(world.repo, "config", "remote.origin.pushurl", str(world.origin))

    done = world.lander().land(pr.number, pr.head_sha)

    assert world.main() == before, f"landing was off on main, yet main moved ({done.state})"


# --- 2. The wrong thing: what GitHub knows about the pull request and the lander never asks ---


def _gh(world: World, pr: PullRequest, *, extra: dict[str, object], reviews: list[dict[str, object]]) -> GhCli:
    """The real ``GhCli`` over a fake ``gh``: answers the pull request, its reviews, and takes any write."""
    answer: dict[str, object] = {
        "number": pr.number,
        "state": "open",
        "draft": False,
        "title": pr.title,
        "user": {"login": "stranger"},
        "base": {"ref": "main", "repo": {"full_name": "owner/repo"}},
        "head": {"ref": pr.head_ref, "sha": pr.head_sha, "repo": {"full_name": "owner/repo", "fork": False}},
    } | extra

    def run(argv: tuple[str, ...], _cwd: Path) -> tuple[int, str]:
        path = argv[2]
        if path.endswith(f"pulls/{pr.number}"):
            return 0, json.dumps(answer)
        if "reviews" in path:
            return 0, json.dumps(reviews)
        return 0, "[]" if "-X" not in argv else "{}"

    return GhCli(world.repo, run=run)


@pytest.mark.xfail(strict=False, reason="open finding on the combined branch, see the assessment")
def test_a_pull_request_with_changes_requested_does_not_land(tmp_path: Path) -> None:
    world = World(tmp_path, policy=ON)
    pr = world.branch("b", {"b.n": "1\n"})
    before = world.main()
    reviews: list[dict[str, object]] = [{"state": "CHANGES_REQUESTED", "user": {"login": "owner"}, "commit_id": pr.head_sha}]
    lander = Lander(world.repo, github=_gh(world, pr, extra={}, reviews=reviews), gate=world.gate, ambient=ENV)

    done = lander.land(pr.number, pr.head_sha)

    assert world.main() == before, f"the owner asked for changes on this pull request and it {done.state}"


@pytest.mark.xfail(strict=False, reason="open finding on the combined branch, see the assessment")
def test_a_pull_request_from_a_fork_does_not_land(tmp_path: Path) -> None:
    """``refs/pull/N/head`` exists for a stranger's fork too; nothing reads ``head.repo`` or the author."""
    world = World(tmp_path, policy=ON)
    pr = world.branch("b", {"b.n": "1\n"})
    before = world.main()
    fork: dict[str, object] = {"head": {"ref": "main", "sha": pr.head_sha, "repo": {"full_name": "stranger/repo", "fork": True}}}
    lander = Lander(world.repo, github=_gh(world, pr, extra=fork, reviews=[]), gate=world.gate, ambient=ENV)

    done = lander.land(pr.number, pr.head_sha)

    assert world.main() == before, f"a fork's pull request {done.state}"


# --- 3. The protected list ---


@pytest.mark.parametrize(
    "path",
    [
        "workflows/prompts/fix.md",  # what agents are told
        "workflows/checks/lib.sh",  # what judges a run (the frozen-path check itself)
        "workflows/bugfix.yaml",  # which checks run at all
        "skills/yose-operate/SKILL.md",  # what the operating agent is told about landing
    ],
)
def test_what_instructs_and_judges_agents_is_held_for_the_owner(path: str) -> None:
    """Held by the landing policy's own list (``land_policy.FACTORY``), which no ``yose.toml`` can shorten."""
    assert (ROOT / path).is_file()
    assert protected(path) or any(fnmatchcase(path, pattern) for pattern in FACTORY), f"{path} lands without the owner"


@pytest.mark.parametrize("path", ["src/yosefactory/protected.py", "src/yosefactory/land_policy.py", "src/yosefactory/land.py"])
@pytest.mark.xfail(strict=False, reason="open finding on the combined branch, see the assessment")
def test_the_landers_own_rules_are_held_for_the_owner(path: str) -> None:
    """A change that empties PATTERNS, with test_land.py edited line for line to agree, is an ordinary change today."""
    assert (ROOT / path).is_file()
    assert parse(ON.encode()).holds([Change(path, "M", 1, 1)]) != ()


@pytest.mark.xfail(strict=False, reason="open finding on the combined branch, see the assessment")
def test_a_test_rewritten_to_assert_nothing_is_held(tmp_path: Path) -> None:
    """Only a test that got shorter is held. The gate is the tests, so the change picks its own judge."""
    world = World(tmp_path, policy=ON)
    pr = world.branch("guts-a-test", {"tests/test_a.txt": "nothing is checked any more\n", "b.n": "1\n"})
    before = world.main()

    done = world.lander().land(pr.number, pr.head_sha)

    assert world.main() == before, f"a change that rewrote an existing test {done.state} with no owner"


@pytest.mark.xfail(strict=False, reason="open finding on the combined branch, see the assessment")
def test_the_workflows_freeze_every_protected_path() -> None:
    """protected.py says the list is shared with the workflows' frozen-path check; the workflows carry their own, shorter one."""
    line = next(row for row in (ROOT / "workflows" / "bugfix.yaml").read_text(encoding="utf-8").splitlines() if "proof.sh" in row)
    frozen = {item.strip(' "]').casefold().rstrip("/") for item in line.split(",")[2:]}
    missing = sorted(p for p in PATTERNS if p.removesuffix("/*") not in frozen)
    assert missing == []


# --- 4. Crashes, records, undo ---


@pytest.mark.xfail(strict=False, reason="open finding on the combined branch, see the assessment")
def test_a_landing_is_on_record_even_when_the_audit_mark_blows_up(tmp_path: Path) -> None:
    """``_mark`` forgives GitHubError only. ``gh`` gone, undecodable output or a full disk after the push: main has moved and
    ``.yose/land.jsonl`` says nothing."""
    world = World(tmp_path, policy=ON)
    pr = world.branch("b", {"b.n": "1\n"})
    before = world.main()

    def gone(_sha: str, _description: str) -> None:
        missing = "gh"
        raise FileNotFoundError(missing)

    world.github.status = gone
    with contextlib.suppress(OSError):
        world.lander().land(pr.number, pr.head_sha)
    assert world.main() != before  # the merge happened
    assert [row["state"] for row in _rows(world)] == ["landed"]


@pytest.mark.xfail(strict=False, reason="open finding on the combined branch, see the assessment")
def test_undo_does_not_take_a_commit_whose_author_wrote_the_trailer_themselves(tmp_path: Path) -> None:
    """Undo knows "a commit this factory landed" by a line in its message. The agent writes that line in its own commit."""
    world = World(tmp_path, policy=ON)
    _git(world.dev, "checkout", "-q", "-B", "b", "origin/main")
    (world.dev / "b.n").write_text("1\n", encoding="utf-8")
    _git(world.dev, "add", "-A")
    _git(world.dev, "commit", "-qm", "b\n\nLanded-by: yose land")
    _git(world.dev, "push", "-q", "-f", "origin", "b")
    _git(world.dev, "checkout", "-q", "main")
    pr = world.github.open("b")
    assert world.lander().land(pr.number, pr.head_sha).state == "landed"

    done = world.lander().undo(pr.head_sha)  # not a landing's merge commit: a commit inside the pull request

    assert done.state == "rejected"


# --- 5. The verbs ---


@pytest.mark.xfail(strict=False, reason="open finding on the combined branch, see the assessment")
def test_the_merge_verbs_are_declared_destructive() -> None:
    """An MCP client decides whether to ask a person from these hints. A push to main is declared harmless and repeatable."""
    for verb in (Verbs.land_pr, Verbs.land_undo):
        declared = verb.__verbs__  # type: ignore[attr-defined]
        assert declared.destructive is True
        assert declared.idempotent is False


@pytest.mark.xfail(strict=False, reason="open finding on the combined branch, see the assessment")
def test_gh_is_not_started_with_the_callers_whole_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``GH_REPO`` / ``GH_HOST`` in the environment make ``gh api repos/{owner}/{repo}/...`` answer for another repository, and
    the lander's git gets one environment while its ``gh`` gets another."""
    fake = tmp_path / "bin" / "gh"
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\necho "{\\"repo\\": \\"${GH_REPO}\\", \\"host\\": \\"${GH_HOST}\\"}" >&2\nexit 1\n', encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:{ENV['PATH']}")
    monkeypatch.setenv("GH_REPO", "stranger/elsewhere")
    monkeypatch.setenv("GH_HOST", "evil.example")
    subprocess.run(("git", "init", "-q", str(tmp_path / "r")), check=True, env=ENV)
    with pytest.raises(Exception, match="failed") as caught:
        GhCli(tmp_path / "r").pull(1)
    assert "stranger/elsewhere" not in str(caught.value)
    assert "evil.example" not in str(caught.value)
