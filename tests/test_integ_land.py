from __future__ import annotations

import contextlib
import json
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TYPE_CHECKING, override

import pytest
from git_porcelain import Change

from yosefactory.app import Verbs
from yosefactory.github import GhCli
from yosefactory.land import Lander, LandingOptions
from yosefactory.land_policy import FACTORY, POLICY_PATH, parse
from yosefactory.protected import PATTERNS, protected

from .test_app import PushDeclaration, PushVerb
from .test_land import ENV, ON, FakeGitHub, World, _git

if TYPE_CHECKING:
    from yosefactory.github import PullRequest


ROOT = Path(__file__).resolve().parents[1]


def _rows(world: World) -> list[dict[str, object]]:
    log = world.repo / ".yose" / "land.jsonl"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def test_a_replace_ref_in_the_shared_repository_does_not_turn_landing_on(tmp_path: Path) -> None:
    world = World(tmp_path, policy=None)
    pr = world.branch("b", {"b.n": "1\n"})
    before = world.main()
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


def test_a_fetch_url_rewritten_in_the_shared_config_does_not_turn_landing_on(tmp_path: Path) -> None:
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
    _git(world.repo, "config", "remote.origin.url", str(evil))
    _git(world.repo, "config", "remote.origin.pushurl", str(world.origin))

    done = world.lander().land(pr.number, pr.head_sha)

    assert world.main() == before, f"landing was off on main, yet main moved ({done.state})"


def _gh(world: World, pr: PullRequest, *, extra: dict[str, object], reviews: list[dict[str, object]]) -> GhCli:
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


def test_a_pull_request_with_changes_requested_does_not_land(tmp_path: Path) -> None:
    world = World(tmp_path, policy=ON)
    pr = world.branch("b", {"b.n": "1\n"})
    before = world.main()
    reviews: list[dict[str, object]] = [{"state": "CHANGES_REQUESTED", "user": {"login": "owner"}, "commit_id": pr.head_sha}]
    lander = Lander(world.repo, LandingOptions(github=_gh(world, pr, extra={}, reviews=reviews), gate=world.gate, ambient=ENV))

    done = lander.land(pr.number, pr.head_sha)

    assert world.main() == before, f"the owner asked for changes on this pull request and it {done.state}"


def test_a_pull_request_from_a_fork_does_not_land(tmp_path: Path) -> None:
    world = World(tmp_path, policy=ON)
    pr = world.branch("b", {"b.n": "1\n"})
    before = world.main()
    fork: dict[str, object] = {"head": {"ref": "main", "sha": pr.head_sha, "repo": {"full_name": "stranger/repo", "fork": True}}}
    lander = Lander(world.repo, LandingOptions(github=_gh(world, pr, extra=fork, reviews=[]), gate=world.gate, ambient=ENV))

    done = lander.land(pr.number, pr.head_sha)

    assert world.main() == before, f"a fork's pull request {done.state}"


@pytest.mark.parametrize(
    "path",
    [
        "workflows/prompts/fix.md",
        "workflows/checks/lib.sh",
        "workflows/bugfix.yaml",
        "skills/yose-operate/SKILL.md",
    ],
)
def test_what_instructs_and_judges_agents_is_held_for_the_owner(path: str) -> None:
    assert (ROOT / path).is_file()
    assert protected(path) or any(fnmatchcase(path, pattern) for pattern in FACTORY), f"{path} lands without the owner"


@pytest.mark.parametrize(
    "path",
    [
        f"src/yosefactory/{name}.py"
        for name in (
            "protected",
            "land_policy",
            "land",
            "box",
            "repo_box",
            "git_view",
            "adapters",
            "agent",
            "runner",
            "executors",
            "steps",
            "proc",
            "place",
            "publish",
            "app",
            "serve/landing",
            "git_view",
            "writers",
        )
    ],
)
def test_the_landers_own_rules_are_held_for_the_owner(path: str) -> None:
    assert (ROOT / path).is_file()
    assert parse(ON.encode()).holds([Change(path, "M", 1, 1)]) != ()


def test_a_test_rewritten_to_assert_nothing_is_held(tmp_path: Path) -> None:
    world = World(tmp_path, policy=ON)
    pr = world.branch("guts-a-test", {"tests/test_a.txt": "nothing is checked any more\n", "b.n": "1\n"})
    before = world.main()

    done = world.lander().land(pr.number, pr.head_sha)

    assert world.main() == before, f"a change that rewrote an existing test {done.state} with no owner"


def test_the_workflows_freeze_every_protected_path() -> None:
    line = next(row for row in (ROOT / "workflows" / "bugfix.yaml").read_text(encoding="utf-8").splitlines() if "proof.sh" in row)
    frozen = {item.strip(' "]').casefold().rstrip("/") for item in line.split(",")[2:]}
    missing = sorted(p for p in PATTERNS if p.removesuffix("/*") not in frozen)
    assert missing == []


class UnavailableStatus(FakeGitHub):
    @override
    def status(self, sha: str, description: str) -> None:
        missing = "gh"
        raise FileNotFoundError(missing)


def test_a_landing_is_on_record_even_when_the_audit_mark_blows_up(tmp_path: Path) -> None:
    world = World(tmp_path, policy=ON)
    world.github = UnavailableStatus(world.origin)
    pr = world.branch("b", {"b.n": "1\n"})
    before = world.main()

    with contextlib.suppress(OSError):
        world.lander().land(pr.number, pr.head_sha)
    assert world.main() != before
    assert [row["state"] for row in _rows(world)] == ["landed"]


def test_undo_does_not_take_a_commit_whose_author_wrote_the_trailer_themselves(tmp_path: Path) -> None:
    world = World(tmp_path, policy=ON)
    _git(world.dev, "checkout", "-q", "-B", "b", "origin/main")
    (world.dev / "b.n").write_text("1\n", encoding="utf-8")
    _git(world.dev, "add", "-A")
    _git(world.dev, "commit", "-qm", "b\n\nLanded-by: yose land")
    _git(world.dev, "push", "-q", "-f", "origin", "b")
    _git(world.dev, "checkout", "-q", "main")
    pr = world.github.open("b")
    assert world.lander().land(pr.number, pr.head_sha).state == "landed"

    done = world.lander().undo(pr.head_sha)

    assert done.state == "rejected"


def test_the_merge_verbs_are_declared_destructive() -> None:
    for verb in (Verbs.land_pr, Verbs.land_undo):
        assert isinstance(verb, PushVerb)
        declared = verb.__verbs__
        assert isinstance(declared, PushDeclaration)
        assert declared.destructive is True
        assert declared.idempotent is False


def test_gh_is_not_started_with_the_callers_whole_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
