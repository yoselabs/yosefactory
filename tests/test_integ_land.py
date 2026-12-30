from __future__ import annotations

import asyncio
import contextlib
import json
import subprocess
from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TYPE_CHECKING, override

import pytest
from any_pipeline import MemoryJournal
from any_workflow import compile_plan, load
from git_porcelain import Change

from yosefactory import publish
from yosefactory.app import Verbs
from yosefactory.github import GhCli, GitHubError
from yosefactory.land import Lander, LandingOptions
from yosefactory.land_policy import FACTORY, POLICY_PATH, parse
from yosefactory.protected import PATTERNS, protected
from yosefactory.publish import landing_gate
from yosefactory.runner import RunResult

from .test_app import PushDeclaration, PushVerb
from .test_land import ENV, ON, FakeGitHub, World, _git

if TYPE_CHECKING:
    from collections.abc import Iterator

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
            "land_guard",
            "git_env",
            "case",
            "install",
            "resume",
            "loop/child",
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


def _run_lander(world: World, readied: list[int]) -> Lander:
    def ready(number: int) -> None:
        readied.append(number)
        world.github.pulls[number] = replace(world.github.pulls[number], draft=False)

    return Lander(world.repo, LandingOptions(github=world.github, gate=world.gate, ambient=ENV, ready=ready))


def test_run_landing_recovers_after_delivery_before_the_coordinator_records_it(tmp_path: Path) -> None:
    world = World(tmp_path, policy=ON)
    pr = world.branch("yose/r", {"b.n": "1\n"}, draft=True)
    ready: list[int] = []
    lander = _run_lander(world, ready)
    first = lander.land_run(pr.number, pr.head_sha, "yose/r")
    assert first.state == "landed"
    assert first.sha == world.main() == pr.head_sha
    assert world.gates == [pr.head_sha]
    again = lander.land_run(pr.number, pr.head_sha, "yose/r")
    assert again.state == "landed"
    assert world.gates == [pr.head_sha]
    assert ready == [pr.number]
    assert len(world.github.statuses) == 1


@pytest.mark.parametrize("failure", ["red", "moved head", "moved target", "target during gate", "review", "ready failed"])
def test_a_run_landing_failure_leaves_the_published_pr_open(tmp_path: Path, failure: str) -> None:
    world = World(tmp_path, policy=ON)
    pr = world.branch("yose/r", {"b.n": "10\n" if failure == "red" else "1\n"}, draft=True)
    ready: list[int] = []
    lander = _run_lander(world, ready)
    if failure == "moved target":
        world.write({"c.n": "1\n"})
        world.commit_main("target advanced")
    elif failure == "moved head":
        _git(world.origin, "update-ref", f"refs/pull/{pr.number}/head", world.main())
    elif failure == "target during gate":

        def advance() -> None:
            world.write({"c.n": "1\n"})
            world.commit_main("target advanced during gate")

        world.on_gate = advance
    elif failure == "review":
        world.on_gate = lambda: world.github.asked.update({pr.number: ("owner",)})
    elif failure == "ready failed":

        def refused(_number: int) -> None:
            message = "ready failed"
            raise GitHubError(message)

        lander = Lander(world.repo, LandingOptions(github=world.github, gate=world.gate, ambient=ENV, ready=refused))
    before = world.main()
    done = lander.land_run(pr.number, pr.head_sha, "yose/r")
    assert done.state in {"held", "rejected", "red"}
    assert done.detail or done.reasons
    if failure != "target during gate":
        assert world.main() == before
    assert world.main() != pr.head_sha
    assert world.github.pull(pr.number).state == "open"
    assert world.github.pull(pr.number).draft
    assert ready == []


def test_a_run_cannot_hand_another_branch_to_the_lander(tmp_path: Path) -> None:
    world = World(tmp_path, policy=ON)
    pr = world.branch("owner-work", {"b.n": "1\n"}, draft=True)
    ready: list[int] = []
    done = _run_lander(world, ready).land_run(pr.number, pr.head_sha, "yose/r")
    assert done.state == "held"
    assert ready == []
    assert world.gates == []


def test_the_landing_gate_runs_the_changed_code_in_repo_box(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(tmp_path, policy=ON)
    key = tmp_path / "outside-key"
    key.write_text("synthetic fixture")
    script = f"""set -eu
    test -z "${{YOSE_LAND_SSH_KEY:-}}"
    test ! -s {key}
    if echo unsafe >> {world.repo}/.git/config; then exit 91; fi
    logs="$(git rev-parse --absolute-git-dir)/gate-logs"
    mkdir -p "$logs"
    echo sandboxed >"$logs/probe"
    echo '{{"run":"probe","state":"ok","steps":{{"probe":{{"step":"probe","status":"pass"}}}}}}' >"$logs/summary.json"
    """
    pr = world.branch("yose/r", {"probe.sh": script})
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text("#!/bin/sh\nexec sh probe.sh\n")
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{ENV['PATH']}")
    monkeypatch.setenv("YOSE_LAND_SSH_KEY", str(key))
    done = Lander(world.repo, LandingOptions(github=world.github, gate=landing_gate, ambient=ENV)).land_run(
        pr.number, pr.head_sha, "yose/r"
    )
    assert done.state == "landed", done
    probes = list((world.repo / ".git/worktrees").glob("*/gate-logs/probe"))
    assert len(probes) == 1
    assert probes[0].read_text().strip() == "sandboxed"


def test_a_run_landing_is_undone_as_one_revert_of_its_whole_range(tmp_path: Path) -> None:
    world = World(tmp_path, policy=ON)
    first = world.branch("yose/r1", {"b.n": "1\n"}, draft=True)
    lander = _run_lander(world, [])
    landed = lander.land_run(first.number, first.head_sha, "yose/r1")
    assert landed.state == "landed"
    second = world.branch("yose/r2", {"c.n": "1\n"}, draft=True)
    assert lander.land_run(second.number, second.head_sha, "yose/r2").state == "landed"
    done = lander.undo(landed.sha)
    assert done.state == "landed", done
    assert world.main() == done.sha
    names = _git(world.origin, "ls-tree", "--name-only", "main").split()
    assert "b.n" not in names
    assert "c.n" in names
    assert _git(world.origin, "merge-base", "--is-ancestor", landed.sha, "main") == "", "reverted, not rewritten"


def test_undo_refuses_a_commit_the_factory_log_does_not_show_as_a_run_landing(tmp_path: Path) -> None:
    world = World(tmp_path, policy=ON)
    pr = world.branch("yose/r", {"b.n": "1\n"}, draft=True)
    landed = _run_lander(world, []).land_run(pr.number, pr.head_sha, "yose/r")
    (world.repo / ".yose" / "land.jsonl").unlink()
    before = world.main()
    done = _run_lander(world, []).undo(landed.sha)
    assert done.state == "rejected"
    assert world.main() == before


def test_a_transient_landing_failure_is_not_saved_so_a_resume_tries_again() -> None:
    answers: Iterator[dict[str, object]] = iter([{"state": "held", "transient": True}, {"state": "landed"}])

    def next_answer(*_args: object) -> dict[str, object]:
        return next(answers)

    def no_lander(_run: str) -> Lander:
        raise AssertionError

    plan = compile_plan(
        load('schema: factory.workflow/2\nname: w\nversion: 1\nnodes:\n  - {id: a, kind: tool, exec: shell, argv: ["true"]}\n')
    )
    journal = MemoryJournal()
    landing = publish.RunLanding(root=Path(), plan=plan, run="r", journal=journal, guard=lambda: None, make=no_lander, land=next_answer)
    done = RunResult("done", ())
    assert asyncio.run(landing.finish(done))["state"] == "held"
    assert asyncio.run(landing.finish(done))["state"] == "landed"
    assert len(asyncio.run(journal.read("r"))) == 1
