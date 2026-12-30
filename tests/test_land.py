"""Landing against a local origin and a fake GitHub: what lands is the commit the gate passed, one at a time, and only when allowed."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from any_lease import Leases
from git_porcelain import Change

from yosefactory.github import GhCli, GitHubError, PullRequest
from yosefactory.land import GateRun, Lander
from yosefactory.land_guard import place
from yosefactory.land_policy import POLICY_PATH, PolicyError, parse
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

ENV = {
    "PATH": os.environ.get("PATH", ""),
    "HOME": os.environ.get("HOME", ""),
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@x",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@x",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}
ON = "[land]\nenabled = true\n"
# The gate of the test repo: every line of every .n file must be a number, and their sum must stay under 10.
CHECK = 'set -e\ntotal=0\nfor f in *.n; do total=$((total + $(cat "$f"))); done\ntest "$total" -lt 10\n'


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(("git", *args), cwd=cwd, check=True, capture_output=True, text=True, env=ENV).stdout.strip()


class FakeGitHub:
    """Pull requests kept beside a bare origin: opening one writes ``refs/pull/N/head`` there, as GitHub does, and a pull
    request whose head is part of its base reads as closed, as GitHub marks it merged."""

    def __init__(self, origin: Path) -> None:
        self.origin = origin
        self.pulls: dict[int, PullRequest] = {}
        self.comments: list[tuple[int, str]] = []
        self.statuses: list[tuple[str, str]] = []
        self.asked: dict[int, tuple[str, ...]] = {}

    def open(self, branch: str, *, draft: bool = False) -> PullRequest:
        number = len(self.pulls) + 1
        sha = _git(self.origin, "rev-parse", f"refs/heads/{branch}")
        _git(self.origin, "update-ref", f"refs/pull/{number}/head", sha)
        self.pulls[number] = PullRequest(number, "open", draft, "main", branch, sha, f"Change {branch}")
        return self.pulls[number]

    def pull(self, number: int) -> PullRequest:
        found = self.pulls[number]
        merged = subprocess.run(("git", "merge-base", "--is-ancestor", found.head_sha, "main"), cwd=self.origin, check=False, env=ENV)
        return replace(found, state="closed") if merged.returncode == 0 else found

    def comment(self, number: int, body: str) -> None:
        self.comments.append((number, body))

    def changes_requested(self, number: int) -> tuple[str, ...]:
        return self.asked.get(number, ())

    def status(self, sha: str, description: str) -> None:
        self.statuses.append((sha, description))


class World:
    """A bare origin, the factory's clone of it, an author's clone, and a fake GitHub."""

    def __init__(self, tmp_path: Path, *, policy: str | None) -> None:
        self.origin = tmp_path / "origin.git"
        self.repo = tmp_path / "factory"
        self.dev = tmp_path / "dev"
        _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(self.origin))
        _git(tmp_path, "clone", "-q", str(self.origin), str(self.dev))
        files: dict[str, str | None] = {"check.sh": CHECK, "a.n": "1\n", "tests/test_a.txt": "a\n"}
        self.write(files if policy is None else files | {POLICY_PATH: policy})
        self.commit_main("first")
        _git(tmp_path, "clone", "-q", str(self.origin), str(self.repo))
        self.github = FakeGitHub(self.origin)
        self.gates: list[str] = []
        self.on_gate: Callable[[], None] | None = None

    def write(self, files: dict[str, str | None]) -> None:
        for name, text in files.items():
            path = self.dev / name
            if text is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")

    def commit_main(self, message: str) -> str:
        _git(self.dev, "add", "-A")
        _git(self.dev, "commit", "-qm", message)
        _git(self.dev, "push", "-q", "origin", "main")
        return _git(self.dev, "rev-parse", "HEAD")

    def branch(self, name: str, files: dict[str, str | None], *, draft: bool = False) -> PullRequest:
        """A pushed branch off the origin's main with ``files`` changed, and its pull request."""
        _git(self.dev, "fetch", "-q", "origin")
        _git(self.dev, "checkout", "-q", "-B", name, "origin/main")
        self.write(files)
        _git(self.dev, "add", "-A")
        _git(self.dev, "commit", "-qm", name)
        _git(self.dev, "push", "-q", "-f", "origin", name)
        _git(self.dev, "checkout", "-q", "main")
        _git(self.dev, "reset", "-q", "--hard", "origin/main")
        return self.github.open(name, draft=draft)

    def main(self) -> str:
        return _git(self.origin, "rev-parse", "main")

    def gate(self, checkout: Path) -> GateRun:
        self.gates.append(_git(checkout, "rev-parse", "HEAD"))
        hook, self.on_gate = self.on_gate, None
        if hook is not None:
            hook()
        done = subprocess.run(("sh", "check.sh"), cwd=checkout, check=False, capture_output=True, text=True)
        return GateRun(ok=done.returncode == 0, report=done.stderr or f"exit {done.returncode}")

    def lander(self, *, wait_s: float = 60) -> Lander:
        return Lander(self.repo, github=self.github, gate=self.gate, ambient=ENV, wait_s=wait_s)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path, policy=ON)


def test_nothing_lands_without_a_policy_on_the_target(tmp_path: Path) -> None:
    world = World(tmp_path, policy=None)
    pr = world.branch("grants-itself", {POLICY_PATH: ON, "b.n": "1\n"})  # the change brings its own permission: not read
    before = world.main()
    done = world.lander().land(pr.number, pr.head_sha)
    assert done.state == "off"
    assert world.main() == before
    assert world.gates == []
    assert world.github.comments == []


def test_a_pull_request_lands_as_the_exact_commit_the_gate_passed(world: World) -> None:
    pr = world.branch("b", {"b.n": "2\n"})
    before = world.main()
    done = world.lander().land(pr.number, pr.head_sha)
    assert done.state == "landed"
    assert world.main() == done.sha
    assert world.gates == [done.sha]  # the gate ran on the commit that is now main, not on the branch
    assert _git(world.origin, "rev-list", "--parents", "-n", "1", "main").split() == [done.sha, before, pr.head_sha]
    assert world.github.pull(pr.number).state == "closed"  # GitHub reads it as merged: its head is in main
    assert world.github.comments[0][1].startswith("yose land: **landed**")
    assert world.github.statuses == [(done.sha, "#1: gate passed on this commit before it became main")]
    log = [json.loads(line) for line in (world.repo / ".yose" / "land.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(row["state"], row["change"], row["sha"]) for row in log] == [("landed", "#1", done.sha)]


def test_a_draft_a_moved_head_and_an_already_landed_pull_request_are_rejected(world: World) -> None:
    draft = world.branch("draft", {"b.n": "1\n"}, draft=True)
    assert world.lander().land(draft.number, draft.head_sha).detail == "the pull request is a draft"
    judged = world.branch("b", {"b.n": "1\n"})
    world.github.pulls[judged.number] = replace(judged, head_sha="0" * 40)  # pushed to after it was judged
    done = world.lander().land(judged.number, judged.head_sha)
    assert (done.state, done.detail.startswith("the head moved")) == ("rejected", True)
    world.github.pulls[judged.number] = judged
    assert world.lander().land(judged.number, judged.head_sha).state == "landed"
    assert world.lander().land(judged.number, judged.head_sha).detail == "the pull request is closed"
    assert world.gates == [world.main()]


def test_a_change_to_the_gate_or_the_policy_is_held_and_no_caller_can_lift_the_hold(world: World) -> None:
    pr = world.branch("weaker-gate", {POLICY_PATH: ON + "max_lines = 9999\n", "Justfile": "check:\n", "b.n": "1\n"})
    done = world.lander().land(pr.number, pr.head_sha)
    assert done.state == "held"
    assert done.reasons == ("Justfile: a path the owner decides", f"{POLICY_PATH}: a path the owner decides")  # case is folded
    assert world.gates == []  # a held change never runs
    assert world.github.comments[-1][1] == f"yose land: **held**\n- `{done.reasons[0]}`\n- `{done.reasons[1]}`"


@pytest.mark.parametrize(
    "path",
    [".Config/x", ".GitHub/workflows/ci.yml", ".Claude/settings.json", "PyProject.toml", "uv.lock", "pytest.ini", "tests/conftest.py"],
)
def test_paths_that_decide_the_verdict_are_held_and_a_policy_can_only_add_to_them(path: str) -> None:
    policy = parse(b'[land]\nenabled = true\nask = ["src/Billing/*"]\n')
    for held in (path, "sitecustomize.py", ".env", ".gitattributes", "mise.toml", "AGENTS.md", "src/billing/core.py"):
        assert policy.holds([Change(held, "M", 1, 1)]) == (f"{held}: a path the owner decides",)


def test_a_removed_or_shortened_test_a_binary_file_and_a_large_change_are_held(world: World) -> None:
    policy = parse(ON.encode())
    assert policy.holds([Change("tests/test_core.py", "M", 2, 80)]) == ("tests/test_core.py: an existing test changed",)
    assert policy.holds([Change("tests/test_core.py", "M", 5, 5)]) == ("tests/test_core.py: an existing test changed",)  # rewritten
    assert policy.holds([Change("tests/test_new.py", "A", 80, 0), Change("src/a.py", "M", 1, 30)]) == ()
    assert policy.holds([Change("payload.bin", "A", 0, 0)]) == ("payload.bin: no countable lines (binary, empty or a mode change)",)
    removed = world.branch("drops-a-test", {"tests/test_a.txt": None})
    assert world.lander().land(removed.number, removed.head_sha).reasons == ("tests/test_a.txt: an existing test removed",)
    large = world.branch("large", {"notes.txt": "x\n" * 601})
    assert world.lander().land(large.number, large.head_sha).reasons == ("601 changed lines, over the limit of 600",)
    added = world.branch("adds-a-test", {"tests/test_b.txt": "b\n"})
    assert world.lander().land(added.number, added.head_sha).state == "landed"


def test_a_red_gate_report_goes_to_the_caller_only_not_to_github_or_the_log(world: World) -> None:
    pr = world.branch("prints", {"b.n": "99\n"})
    lander = world.lander()
    lander._gate = lambda _checkout: GateRun(ok=len(world.gates) > 0 or bool(world.gates.append("x")), report="token=ghp_FAKE")
    done = lander.land(pr.number, pr.head_sha)
    assert (done.state, done.detail) == ("red", "token=ghp_FAKE")
    assert world.github.comments == [(pr.number, "yose land: **red**")]
    assert "ghp_FAKE" not in (world.repo / ".yose" / "land.jsonl").read_text(encoding="utf-8")


def test_git_hooks_planted_in_the_shared_repository_do_not_run_in_a_landing(world: World, tmp_path: Path) -> None:
    marker = tmp_path / "hook-ran"
    hooks = world.repo / ".git" / "hooks"
    for name in ("post-commit", "post-merge", "pre-push", "reference-transaction", "post-checkout"):
        (hooks / name).write_text(f"#!/bin/sh\ntouch {marker}\n", encoding="utf-8")
        (hooks / name).chmod(0o755)
    pr = world.branch("b", {"b.n": "1\n"})
    assert world.lander().land(pr.number, pr.head_sha).state == "landed"
    assert not marker.exists()


def test_a_conflict_goes_back_with_its_files_and_leaves_the_queue_usable(world: World) -> None:
    first = world.branch("one", {"a.n": "2\n"})
    second = world.branch("two", {"a.n": "3\n"})
    assert world.lander().land(first.number, first.head_sha).state == "landed"
    after_first = world.main()
    done = world.lander().land(second.number, second.head_sha)
    assert (done.state, done.reasons) == ("conflict", ("a.n",))
    assert world.main() == after_first
    third = world.branch("three", {"c.n": "1\n"})
    assert world.lander().land(third.number, third.head_sha).state == "landed"


def test_two_changes_that_pass_alone_and_fail_together_do_not_both_land(world: World) -> None:
    first = world.branch("five", {"b.n": "5\n"})  # 1 + 5 passes
    second = world.branch("four", {"c.n": "4\n"})  # 1 + 4 passes; 1 + 5 + 4 does not
    assert world.lander().land(first.number, first.head_sha).state == "landed"
    after_first = world.main()
    done = world.lander().land(second.number, second.head_sha)
    assert done.state == "red"
    assert world.main() == after_first
    assert world.gates[-1] == after_first  # main was checked on its own before the change was blamed


def test_a_red_target_is_reported_as_such_and_not_blamed_on_the_change(world: World) -> None:
    world.write({"a.n": "50\n"})
    broken = world.commit_main("someone broke main")
    pr = world.branch("innocent", {"b.n": "1\n"})
    done = world.lander().land(pr.number, pr.head_sha)
    assert done.state == "base_red"
    assert world.main() == broken


def test_when_main_moves_during_the_gate_the_merge_is_built_and_checked_again(world: World) -> None:
    pr = world.branch("b", {"b.n": "1\n"})

    def someone_pushes() -> None:
        world.write({"c.n": "1\n"})
        world.commit_main("pushed while the gate ran")

    world.on_gate = someone_pushes
    done = world.lander().land(pr.number, pr.head_sha)
    assert done.state == "landed"
    assert len(world.gates) == 2
    assert world.gates[-1] == done.sha == world.main()
    assert _git(world.origin, "log", "-1", "--format=%s", "main^1") == "pushed while the gate ran"  # nothing was overwritten
    assert {"a.n", "b.n", "c.n"} <= set(_git(world.origin, "ls-tree", "--name-only", "main").split())


def test_slots_finishing_at_once_land_one_after_the_other_each_checked_on_top_of_the_last(world: World) -> None:
    pulls = [world.branch(name, {f"{name}.n": "1\n"}) for name in ("p", "q", "r")]
    results: list[str] = []

    def one(pr: PullRequest) -> None:
        results.append(world.lander().land(pr.number, pr.head_sha).state)

    threads = [threading.Thread(target=one, args=(pr,)) for pr in pulls]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == ["landed"] * 3
    first_parents = _git(world.origin, "rev-list", "--first-parent", "-n", "3", "main").split()
    assert first_parents == list(reversed(world.gates))  # every commit on main is one the gate passed, in landing order


def test_a_batch_runs_the_gate_once_and_main_moves_to_the_checked_commit(world: World) -> None:
    pulls = [world.branch(name, {f"{name}.n": "1\n"}) for name in ("p", "q", "r", "s")]
    before = world.main()
    done = world.lander().land_many([(pr.number, pr.head_sha) for pr in pulls])
    assert [one.state for one in done] == ["landed"] * 4
    assert world.gates == [world.main()] == [done[-1].sha]  # one gate run for four pull requests, on the commit that is now main
    assert _git(world.origin, "rev-list", "--first-parent", f"{before}..main").split() == [one.sha for one in reversed(done)]
    assert world.github.statuses == [(world.main(), "#4: gate passed on this commit before it became main")]
    assert len(world.github.comments) == 4


def test_every_rule_still_applies_to_each_pull_request_of_a_batch(world: World) -> None:
    good = world.branch("good", {"b.n": "1\n"})
    gate = world.branch("gate", {"justfile": "check:\n"})
    draft = world.branch("draft", {"c.n": "1\n"}, draft=True)
    clash = world.branch("clash", {"b.n": "2\n"})  # conflicts with good, which is merged first
    asked = world.branch("asked", {"d.n": "1\n"})
    world.github.asked[asked.number] = ("iorlas",)
    done = world.lander().land_many([(pr.number, pr.head_sha) for pr in (good, gate, draft, clash, asked)])
    assert [one.state for one in done] == ["landed", "held", "rejected", "conflict", "held"]
    assert world.gates == [world.main()] == [done[0].sha]
    assert set(_git(world.origin, "ls-tree", "--name-only", "main").split()) == {"a.n", "b.n", "check.sh", "tests", "yose.toml"}


def test_a_red_batch_is_bisected_to_the_culprit_and_the_rest_lands(world: World) -> None:
    names = ("p", "q", "bad", "r", "s", "t", "u", "v")
    pulls = [world.branch(name, {f"{name}.n": "50\n" if name == "bad" else "1\n"}) for name in names]
    done = world.lander().land_many([(pr.number, pr.head_sha) for pr in pulls])
    assert [one.state for one in done] == ["landed", "landed", "red", "landed", "landed", "landed", "landed", "landed"]
    assert len(world.gates) == 5  # the whole, three halvings among eight, the rest again; eight separate landings would take nine
    assert world.gates[-1] == world.main() == done[-1].sha
    assert "bad.n" not in _git(world.origin, "ls-tree", "--name-only", "main").split()


def test_two_culprits_are_both_taken_out_and_a_pair_that_only_fails_together_loses_its_later_half(world: World) -> None:
    pulls = [world.branch(name, {f"{name}.n": size}) for name, size in (("p", "4\n"), ("bad", "50\n"), ("q", "4\n"), ("r", "1\n"))]
    done = world.lander().land_many([(pr.number, pr.head_sha) for pr in pulls])
    # a=1, p=4, q=4 pass apart and reach 9; r=1 makes 10: r is the first merge that is red, so r goes
    assert [one.state for one in done] == ["landed", "red", "landed", "red"]
    assert world.gates[-1] == world.main()


def test_a_batch_on_a_red_target_blames_nobody(world: World) -> None:
    world.write({"a.n": "50\n"})
    broken = world.commit_main("someone broke main")
    pulls = [world.branch(name, {f"{name}.n": "1\n"}) for name in ("p", "q", "r")]
    done = world.lander().land_many([(pr.number, pr.head_sha) for pr in pulls])
    assert [one.state for one in done] == ["base_red"] * 3
    assert world.main() == broken


def test_a_batch_is_rebuilt_whole_when_main_moves_during_the_gate(world: World) -> None:
    pulls = [world.branch(name, {f"{name}.n": "1\n"}) for name in ("p", "q")]

    def someone_pushes() -> None:
        world.write({"c.n": "1\n"})
        world.commit_main("pushed while the gate ran")

    world.on_gate = someone_pushes
    done = world.lander().land_many([(pr.number, pr.head_sha) for pr in pulls])
    assert [one.state for one in done] == ["landed", "landed"]
    assert len(world.gates) == 2
    assert world.gates[-1] == world.main()
    assert {"a.n", "c.n", "p.n", "q.n"} <= set(_git(world.origin, "ls-tree", "--name-only", "main").split())


def test_a_landing_that_cannot_get_its_turn_says_busy(world: World) -> None:
    pr = world.branch("b", {"b.n": "1\n"})
    with Leases(world.repo / ".yose" / "leases").acquire("land", 1, label="another landing"):
        assert world.lander(wait_s=0).land(pr.number, pr.head_sha).state == "busy"
    assert world.github.comments == []


def test_undo_reverts_a_landed_change_through_the_same_gate_and_keeps_history(world: World) -> None:
    before_tree = _git(world.origin, "rev-parse", "main^{tree}")
    pr = world.branch("b", {"b.n": "1\n"})
    landed = world.lander().land(pr.number, pr.head_sha)
    later = world.branch("c", {"c.n": "1\n"})
    assert world.lander().land(later.number, later.head_sha).state == "landed"
    done = world.lander().undo(landed.sha)
    assert done.state == "landed"
    assert world.main() == done.sha == world.gates[-1]
    assert _git(world.origin, "ls-tree", "--name-only", "main").split() == ["a.n", "c.n", "check.sh", "tests", "yose.toml"]
    assert _git(world.origin, "merge-base", "--is-ancestor", landed.sha, "main") == ""  # reverted, not rewritten
    assert before_tree != _git(world.origin, "rev-parse", "main^{tree}")  # the later change stayed


def test_an_undo_that_would_leave_main_red_is_not_pushed(world: World) -> None:
    fix = world.branch("lowers-a", {"a.n": "0\n"})
    landed = world.lander().land(fix.number, fix.head_sha)
    big = world.branch("nine", {"b.n": "9\n"})  # passes only because a is 0 now
    assert world.lander().land(big.number, big.head_sha).state == "landed"
    tip = world.main()
    assert world.lander().undo(landed.sha).state == "red"
    assert world.main() == tip


def test_undo_takes_only_the_full_id_of_a_commit_this_factory_landed(world: World) -> None:
    world.write({POLICY_PATH: ON + 'ask = ["*.txt"]\n'})
    tightened = world.commit_main("owner: tighter policy")
    pr = world.branch("b", {"b.n": "1\n"})
    landed = world.lander().land(pr.number, pr.head_sha)
    tip = world.main()
    refused = [world.lander().undo(sha) for sha in (tightened, pr.head_sha, landed.sha[:12], "origin/main", "--help", "0" * 40)]
    assert [done.state for done in refused] == ["rejected"] * 6
    assert refused[0].detail == "not a commit this factory landed; the owner reverts it"
    assert world.main() == tip
    assert len((world.repo / ".yose" / "land.jsonl").read_text(encoding="utf-8").splitlines()) == 7  # every refusal is on record


def _off_world(tmp_path: Path) -> tuple[World, PullRequest, str]:
    """Landing off, a pull request that would pass, and a commit (never pushed to main) whose tree carries an enabled policy."""
    world = World(tmp_path, policy=None)
    pr = world.branch("wants-in", {"b.n": "1\n"})
    world.branch("forged", {POLICY_PATH: ON})
    return world, pr, _git(world.origin, "rev-parse", "refs/heads/forged")


def test_off_stays_off_when_a_replace_ref_swaps_main_for_a_commit_with_a_policy(tmp_path: Path) -> None:
    world, pr, forged = _off_world(tmp_path)
    before = world.main()
    _git(world.repo, "fetch", "-q", "origin", "forged")
    _git(world.repo, "replace", before, forged)  # git now reads the forged commit wherever main's tip is asked for
    assert _git(world.repo, "show", f"{before}:{POLICY_PATH}") == ON.strip()  # the attack works on plain git
    assert world.lander().land(pr.number, pr.head_sha).state == "off"
    assert world.lander().undo(before).state == "off"
    assert world.main() == before


def test_off_stays_off_when_the_config_fetches_from_one_place_and_pushes_to_another(tmp_path: Path) -> None:
    world, pr, _forged = _off_world(tmp_path)
    before = world.main()
    evil = tmp_path / "evil.git"  # a copy of the origin whose main carries an enabled policy
    _git(tmp_path, "clone", "-q", "--bare", str(world.origin), str(evil))
    _git(evil, "update-ref", "refs/heads/main", "refs/heads/forged")
    _git(evil, "update-ref", f"refs/pull/{pr.number}/head", pr.head_sha)
    _git(world.repo, "config", "remote.origin.url", str(evil))
    _git(world.repo, "config", "remote.origin.pushurl", str(world.origin))
    done = world.lander().land(pr.number, pr.head_sha)
    assert (done.state, "must be one place" in done.detail) == ("rejected", True)
    assert world.lander().undo(before).state == "rejected"
    assert world.main() == before
    assert world.gates == []


def test_a_repository_that_holds_slots_is_refused_whatever_its_policy_says(world: World) -> None:
    pr = world.branch("b", {"b.n": "1\n"})
    before = world.main()
    Pool(world.repo, ENV).ensure(1, "HEAD")
    done = world.lander().land(pr.number, pr.head_sha)
    assert (done.state, "a clone of its own" in done.detail) == ("rejected", True)
    assert world.lander().undo(before).state == "rejected"
    assert world.main() == before


def test_a_persons_changes_requested_holds_the_landing_until_it_is_cleared(world: World) -> None:
    pr = world.branch("b", {"b.n": "1\n"})
    world.github.asked[pr.number] = ("iorlas",)
    done = world.lander().land(pr.number, pr.head_sha)
    assert (done.state, done.reasons, world.gates) == ("held", ("changes requested by iorlas",), [])
    world.github.asked.clear()  # approved or dismissed
    assert world.lander().land(pr.number, pr.head_sha).state == "landed"


def test_gh_reads_the_latest_verdict_of_each_reviewer(tmp_path: Path) -> None:
    def review(login: str, state: str) -> dict[str, object]:
        return {"user": {"login": login}, "state": state}

    history = [review("ann", "CHANGES_REQUESTED"), review("bob", "CHANGES_REQUESTED"), review("cy", "CHANGES_REQUESTED")]
    history += [review("ann", "COMMENTED"), review("bob", "APPROVED"), review("cy", "DISMISSED"), review("dee", "COMMENTED")]
    gh = GhCli(tmp_path, run=lambda _argv, _cwd: (0, json.dumps(history)))
    assert gh.changes_requested(7) == ("ann",)  # a later comment leaves her request standing; approval and dismissal clear one
    with pytest.raises(GitHubError):
        GhCli(tmp_path, run=lambda _argv, _cwd: (0, '[{"state": "APPROVED"}]')).changes_requested(7)


def test_the_factorys_own_rules_are_held_without_any_policy_entry() -> None:
    policy = parse(ON.encode())
    for path in ("workflows/bugfix.yaml", "prompts/implement.md", "skills/yose-run/SKILL.md", "src/yosefactory/land.py"):
        assert policy.holds([Change(path, "M", 1, 1)]) == (f"{path}: a path the owner decides",)
    for path in (
        "src/yosefactory/Land_Policy.py",
        "src/yosefactory/protected.py",
        "src/yosefactory/github.py",
        "src/yosefactory/verify.py",
    ):
        assert policy.holds([Change(path, "M", 1, 1)])
    assert policy.holds([Change("src/yosefactory/history.py", "M", 1, 1)]) == ()


def test_a_pull_request_from_a_fork_is_rejected(world: World) -> None:
    pr = world.branch("b", {"b.n": "1\n"})
    world.github.pulls[pr.number] = replace(pr, fork=True)
    assert world.lander().land(pr.number, pr.head_sha).detail == "the pull request comes from another repository"
    assert world.gates == []


def test_one_place_whatever_the_transport() -> None:
    same = (
        "https://github.com/Yoselabs/yosefactory.git",
        "git@github.com:yoselabs/yosefactory",
        "ssh://git@github.com/yoselabs/yosefactory/",
    )
    assert len({place(url) for url in same}) == 1
    assert place("https://github.com/evil/yosefactory") != place(same[0])
    assert place("ssh://git@host:2222/a/b.git") == "host:2222/a/b"


def test_undo_refuses_a_commit_inside_a_pull_request_that_carries_the_trailer_by_hand(world: World) -> None:
    _git(world.dev, "checkout", "-q", "-B", "b", "origin/main")
    world.write({"b.n": "1\n"})
    _git(world.dev, "add", "-A")
    _git(world.dev, "commit", "-qm", "b\n\nLanded-by: yose land")
    _git(world.dev, "push", "-q", "-f", "origin", "b")
    _git(world.dev, "checkout", "-q", "main")
    pr = world.github.open("b")
    landed = world.lander().land(pr.number, pr.head_sha)
    assert world.lander().undo(pr.head_sha).state == "rejected"  # the author's commit, not the landing's merge
    assert world.lander().undo(landed.sha).state == "landed"


def test_a_landing_is_on_record_whatever_the_audit_mark_and_the_comment_do(world: World) -> None:
    def gone(*_args: object) -> None:
        missing = "gh"
        raise FileNotFoundError(missing)

    world.github.status = gone  # type: ignore[method-assign]
    world.github.comment = gone  # type: ignore[method-assign]
    pr = world.branch("b", {"b.n": "1\n"})
    done = world.lander().land(pr.number, pr.head_sha)
    assert (done.state, world.main()) == ("landed", done.sha)
    assert json.loads((world.repo / ".yose" / "land.jsonl").read_text(encoding="utf-8"))["state"] == "landed"


def test_gh_is_not_pointed_elsewhere_by_the_callers_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "bin" / "gh"
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\necho "repo=${GH_REPO} host=${GH_HOST}" >&2\nexit 1\n', encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:{ENV['PATH']}")
    monkeypatch.setenv("GH_REPO", "stranger/elsewhere")
    monkeypatch.setenv("GH_HOST", "evil.example")
    with pytest.raises(GitHubError, match=r"repo= host=$"):
        GhCli(tmp_path).pull(1)


def test_undo_is_off_without_a_policy(tmp_path: Path) -> None:
    world = World(tmp_path, policy=None)
    assert world.lander().undo(world.main()).state == "off"


def test_policy_file_must_be_exact() -> None:
    assert parse(None).enabled is False
    assert parse(b"").enabled is False
    assert parse(b'[land]\nenabled = true\nask = ["docs/*"]\n').holds(()) == ()
    for bad in (b"enabld = true\n", b'enabled = "yes"\n', b"ask = [1]\n", b"\xff", b"max_lines = true\n", b'target = "../x"\n'):
        with pytest.raises(PolicyError):
            parse(bad if bad[:1] == b"\xff" else b"[land]\n" + bad)


def test_a_broken_policy_lands_nothing(tmp_path: Path) -> None:
    world = World(tmp_path, policy="[land]\nenabld = true\n")
    pr = world.branch("b", {"b.n": "1\n"})
    done = world.lander().land(pr.number, pr.head_sha)
    assert (done.state, "unknown [land] keys" in done.detail) == ("rejected", True)


def test_gh_reads_a_pull_request_and_refuses_a_malformed_answer(tmp_path: Path) -> None:
    calls: list[tuple[str, ...]] = []
    ours = {"full_name": "o/r"}
    answer: dict[str, object] = {"state": "open", "draft": False, "title": "T", "base": {"ref": "main", "repo": ours}}
    answer["head"] = {"ref": "yose/r1", "sha": "abc", "repo": ours}

    def run(argv: tuple[str, ...], _cwd: Path) -> tuple[int, str]:
        calls.append(argv)
        return 0, json.dumps(answer)

    gh = GhCli(tmp_path, run=run)
    assert gh.pull(7) == PullRequest(7, "open", draft=False, base_ref="main", head_ref="yose/r1", head_sha="abc", title="T")
    answer["head"] = {"ref": "yose/r1", "sha": "abc", "repo": {"full_name": "stranger/r"}}
    assert gh.pull(7).fork is True
    answer["head"] = {"ref": "yose/r1", "sha": "abc", "repo": None}  # the fork was deleted
    assert gh.pull(7).fork is True
    gh.comment(7, "hello")
    gh.status("abc", "passed")
    assert calls[4][:3] == ("gh", "api", "repos/{owner}/{repo}/statuses/abc")
    assert "context=yose/land" in calls[4]
    assert calls[0] == ("gh", "api", "repos/{owner}/{repo}/pulls/7")
    assert calls[3][-1] == "body=hello"
    with pytest.raises(GitHubError):
        GhCli(tmp_path, run=lambda _argv, _cwd: (0, '{"state": "open"}')).pull(7)
    with pytest.raises(GitHubError):
        GhCli(tmp_path, run=lambda _argv, _cwd: (1, "HTTP 404")).pull(7)
