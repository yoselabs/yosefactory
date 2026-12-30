from __future__ import annotations

import contextlib
import json
import re
import subprocess
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import git_porcelain
from any_lease import Leases, LeaseTimeoutError
from git_porcelain import Delivered, MergeStarted, Moved, Sha

from yosefactory.git_env import for_repo
from yosefactory.github import GitHub, GitHubError, PullRequest
from yosefactory.land_guard import require_own_clone
from yosefactory.land_policy import POLICY_PATH, PolicyError, parse

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from git_porcelain import Repo, Worktree

    from yosefactory.land_policy import Policy

__all__ = ["GateRun", "Lander", "Landing"]

_CHECKOUT = Path(".yose") / "land"
_LEASES = Path(".yose") / "leases"
_LOG = Path(".yose") / "land.jsonl"
_ROUNDS = 3
_COMMIT_WITH_ONE_PARENT_FIELDS = 2
_TRAILER = "Landed-by: yose land"
_FULL_SHA = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True, slots=True, kw_only=True)
class LandingOptions:
    github: GitHub
    gate: Callable[[Path], GateRun]
    ambient: Mapping[str, str]
    wait_s: float = 3600
    configure_git: Callable[[Mapping[str, str]], Mapping[str, str]] | None = None
    ready: Callable[[int], None] | None = None


@dataclass(frozen=True, slots=True)
class GateRun:
    ok: bool
    report: str = ""


@dataclass(frozen=True, slots=True)
class Landing:
    state: str
    change: str
    head: str = ""
    base: str = ""
    sha: str = ""
    reasons: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True, slots=True)
class _At:
    change: str
    head: str
    target: str
    base: Sha

    def end(self, state: str, *, sha: str = "", reasons: tuple[str, ...] = (), detail: str = "") -> Landing:
        return Landing(state, self.change, self.head, self.base, sha, reasons, detail)


@dataclass(frozen=True, slots=True)
class _Merged:
    at: _At
    pr: PullRequest
    sha: Sha


class Lander:
    def __init__(self, repo: Path, options: LandingOptions) -> None:
        github = options.github
        gate = options.gate
        ambient = options.ambient
        wait_s = options.wait_s
        configure_git = options.configure_git
        self._root = repo
        ambient = for_repo(ambient)
        if configure_git is not None:
            ambient = configure_git(ambient)
        self.ambient = {**ambient, **git_porcelain.hardened_env(ambient), "GIT_NO_REPLACE_OBJECTS": "1"}
        self._repo: Repo = git_porcelain.RealRepo(repo, ambient=self.ambient)
        self._github = github
        self._gate = gate
        self._ready = options.ready
        self._leases = Leases(repo / _LEASES)
        self._wait_s = wait_s

    def land(self, number: int, head: str) -> Landing:
        return self.land_many([(number, head)])[0]

    def land_many(self, requests: Sequence[tuple[int, str]]) -> tuple[Landing, ...]:
        label = ", ".join(f"#{number}" for number, _ in requests)
        try:
            require_own_clone(self._repo, self._root, self._root / _CHECKOUT)
            with self._leases.acquire("land", 1, timeout=self._wait_s, label=label):
                done = self._batch(requests)
        except LeaseTimeoutError:
            done = tuple(Landing("busy", f"#{number}", head) for number, head in requests)
        except (GitHubError, PolicyError, ValueError) as exc:
            done = tuple(Landing("rejected", f"#{number}", head, detail=str(exc)) for number, head in requests)
        for (number, _), one in zip(requests, done, strict=True):
            self._record(one)
            if one.state not in {"off", "busy"}:
                self._tell(number, one)
        return done

    def land_run(self, number: int, head: str, branch: str) -> Landing:
        done = self._queued(f"#{number}", lambda: self._run_pr(number, head, branch))
        if done.state not in {"off", "busy"}:
            self._tell(number, done)
        return done

    def _run_pr(self, number: int, head: str, branch: str) -> Landing:
        pr = self._github.pull(number)
        if pr.head_ref != branch:
            return Landing("held", f"#{number}", head, detail="not this run's pull request")
        self._repo.fetch("origin", refspecs=[f"+refs/pull/{number}/head:refs/yose/land/pr-{number}", *_target_spec(pr.base_ref)])
        base = self._repo.commit(_tracking(pr.base_ref))
        at = _At(f"#{number}", head, pr.base_ref, base)
        fetched = self._repo.commit(f"refs/yose/land/pr-{number}")
        if not (head == pr.head_sha == fetched):
            return at.end("held", detail="the published head moved after the run's gate")
        if head == base or self._repo.is_ancestor(head, base):
            return at.end("landed", sha=head, detail="the target already holds this run's head")
        policy = parse(self._repo.read_regular(base, POLICY_PATH))
        checkout = self._checkout(pr.base_ref, base)
        verdict = self._judge(replace(pr, draft=False), policy, at, checkout)
        if verdict is not None:
            return verdict
        if not self._repo.is_ancestor(base, head):
            return at.end("held", detail="the target moved; the exact gated head cannot fast-forward it")
        return self._run_green(checkout, at, pr, fetched)

    def _run_green(self, checkout: Worktree, at: _At, pr: PullRequest, fetched: Sha) -> Landing:
        checkout.reset(at.head, mode="hard")
        gate = self._gate(self._root / _CHECKOUT / pr.base_ref)
        if not gate.ok:
            return at.end("red", detail=gate.report)
        current = self._github.pull(pr.number)
        if current != pr or self._changed(at, pr):
            return at.end("held", detail="the pull request or target changed during the landing gate")
        if self._github.changes_requested(pr.number):
            return at.end("held", detail="changes requested during the landing gate")
        if pr.draft:
            if self._ready is None:
                return at.end("held", detail="no coordinator can mark the pull request ready")
            self._ready(pr.number)
        done = self._publish(checkout, fetched, at)
        return done or at.end("held", detail="the target changed before delivery; PR remains open")

    def _changed(self, at: _At, pr: PullRequest) -> bool:
        pin = f"refs/yose/land/pr-{pr.number}"
        self._repo.fetch("origin", refspecs=[f"+refs/pull/{pr.number}/head:{pin}", *_target_spec(at.target)])
        return self._repo.commit(pin) != at.head or self._repo.commit(_tracking(at.target)) != at.base

    def undo(self, sha: str) -> Landing:
        change = f"undo {sha[:12]}"
        return self._queued(change, lambda: self._undo(sha, change))

    def _queued(self, change: str, work: Callable[[], Landing]) -> Landing:
        try:
            require_own_clone(self._repo, self._root, self._root / _CHECKOUT)
            with self._leases.acquire("land", 1, timeout=self._wait_s, label=change):
                done = work()
        except LeaseTimeoutError:
            done = Landing("busy", change)
        except (GitHubError, PolicyError, ValueError) as exc:
            done = Landing("rejected", change, detail=str(exc))
        self._record(done)
        return done

    def _batch(self, requests: Sequence[tuple[int, str]]) -> tuple[Landing, ...]:
        pulls = {number: self._github.pull(number) for number, _ in requests}
        targets = {pr.base_ref for pr in pulls.values()}
        if len(targets) != 1:
            message = f"one batch lands into one branch, not {', '.join(sorted(targets))}"
            raise ValueError(message)
        (target,) = targets
        done: dict[int, Landing] = {}
        for _ in range(_ROUNDS):
            pins = [f"+refs/pull/{number}/head:refs/yose/land/pr-{number}" for number in pulls]
            self._repo.fetch("origin", refspecs=[*pins, *_target_spec(target)])
            base = self._repo.commit(_tracking(target))
            policy = parse(self._repo.read_regular(base, POLICY_PATH))
            checkout = self._checkout(target, base)
            done = {}
            ready: list[tuple[_At, PullRequest]] = []
            for number, head in requests:
                at = _At(f"#{number}", head, target, base)
                verdict = self._judge(pulls[number], policy, at, checkout)
                if verdict is None:
                    ready.append((at, pulls[number]))
                else:
                    done[number] = verdict
            if self._land_ready(checkout, ready, done):
                return tuple(done[number] for number, _ in requests)
        moved = f"{target} changed during {_ROUNDS} attempts"
        return tuple(done.get(number) or Landing("moved", f"#{number}", head, detail=moved) for number, head in requests)

    def _judge(self, pr: PullRequest, policy: Policy, at: _At, checkout: Worktree) -> Landing | None:
        refusal = _refusal(pr, policy, at.head, self._repo.commit(f"refs/yose/land/pr-{pr.number}"))
        if refusal is not None:
            return at.end(refusal[0], detail=refusal[1])
        changes = checkout.diff(self._repo.merge_base(at.base, at.head) or at.base, at.head, cap=0).changes
        if not changes:
            return at.end("rejected", detail="the pull request changes nothing")
        asked = tuple(f"changes requested by {who}" for who in self._github.changes_requested(pr.number))
        reasons = (*asked, *policy.holds(changes))
        return at.end("held", reasons=reasons) if reasons else None

    def _land_ready(self, checkout: Worktree, ready: list[tuple[_At, PullRequest]], done: dict[int, Landing]) -> bool:
        chain = self._green(checkout, self._merge_all(checkout, ready, done), done)
        if not chain:
            return True
        at = chain[-1].at
        published = self._publish(checkout, chain[-1].sha, at)
        if published is None:
            return False
        for merged in chain:
            landed = published.state == "landed"
            done[merged.pr.number] = merged.at.end(published.state, sha=merged.sha if landed else "", detail=published.detail)
        return True

    def _merge_all(self, checkout: Worktree, ready: list[tuple[_At, PullRequest]], done: dict[int, Landing]) -> list[_Merged]:
        chain: list[_Merged] = []
        if ready:
            checkout.reset(ready[0][0].base, mode="hard")
        for at, pr in ready:
            started = checkout.start_merge(at.head)
            if not isinstance(started, MergeStarted):
                done[pr.number] = at.end("rejected", detail="the target already holds this head")
            elif started.conflicts:
                checkout.abort_merge()
                done[pr.number] = at.end("conflict", reasons=started.conflicts)
            else:
                chain.append(_Merged(at, pr, checkout.finish_merge(_message(pr))))
        return chain

    def _green(self, checkout: Worktree, chain: list[_Merged], done: dict[int, Landing]) -> list[_Merged]:
        while chain:
            path, at = self._root / _CHECKOUT / chain[0].at.target, chain[0].at

            def gate_at(rev: str, path: Path = path) -> GateRun:
                checkout.reset(rev, mode="hard")
                return self._gate(path)

            whole = gate_at(chain[-1].sha)
            if whole.ok:
                return chain
            low, high, report = 0, len(chain) - 1, whole.report
            while low < high:
                middle = (low + high) // 2
                half = gate_at(chain[middle].sha)
                low, high, report = (middle + 1, high, report) if half.ok else (low, middle, half.report)
            if low == 0 and not gate_at(at.base).ok:
                for merged in chain:
                    done[merged.pr.number] = merged.at.end("base_red", detail=f"{at.target} fails the gate without this change")
                return []
            culprit = chain.pop(low)
            done[culprit.pr.number] = culprit.at.end("red", detail=report)
            chain = self._merge_all(checkout, [(merged.at, merged.pr) for merged in chain], done)
        return []

    def _undo(self, sha: str, change: str) -> Landing:
        for _ in range(_ROUNDS):
            target, base, policy = self._target()
            at = _At(change, "", target, base)
            if (refused := self._undo_refusal(sha, policy, at)) is not None:
                return refused
            if (before := self._run_landing(sha)) is not None:
                done = self._revert_run(self._checkout(target, base), (before, sha), at)
                if done is None:
                    continue
                return done
            landings = self.git_command(self._root, "rev-list", "--first-parent", "--merges", base).split()
            if sha not in landings or _TRAILER not in self.git_command(self._root, "log", "-1", "--format=%B", sha).splitlines():
                return at.end("rejected", detail="not a commit this factory landed; the owner reverts it")
            done = self._revert(self._checkout(target, base), sha, at)
            if done is not None:
                return done
        return Landing("moved", change, detail=f"the target changed during {_ROUNDS} attempts")

    def _undo_refusal(self, sha: str, policy: Policy, at: _At) -> Landing | None:
        if not policy.enabled:
            return at.end("off")
        if _FULL_SHA.fullmatch(sha) is None:
            return at.end("rejected", detail="undo takes the full id of a landed commit")
        if self._repo.tree(f"{sha}^{{commit}}") is None or not (sha == at.base or self._repo.is_ancestor(sha, at.base)):
            return at.end("rejected", detail=f"{at.target} does not hold this commit")
        return None

    def _run_landing(self, sha: str) -> str | None:
        # Return the target tip a run landing was delivered onto, read from the factory's own log; None if sha is not one.
        log = self._root / _LOG
        for line in log.read_text(encoding="utf-8").splitlines() if log.is_file() else []:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            before = row.get("base", "") if isinstance(row, dict) else ""
            if _is_run_landing(row, sha) and _FULL_SHA.fullmatch(str(before)) and self._repo.is_ancestor(str(before), sha):
                return str(before)
        return None

    def _revert_run(self, checkout: Worktree, span: tuple[str, str], at: _At) -> Landing | None:
        before, sha = span
        path = self._root / _CHECKOUT / at.target
        if self.git_command(path, "rev-list", "--merges", f"{before}..{sha}").strip():
            return at.end("rejected", detail="the run landing holds a merge commit; the owner reverts it")
        if self._try_git(path, "revert", "--no-commit", f"{before}..{sha}") is None:
            conflicts = checkout.unmerged()
            self._try_git(path, "revert", "--abort")
            return at.end("conflict", reasons=conflicts)
        if self._try_git(path, "commit", "-m", f"Revert run landing {sha[:12]}") is None:
            self._try_git(path, "revert", "--abort")
            return at.end("rejected", detail="the revert changes nothing")
        return self._after_revert(checkout, path, at)

    def _revert(self, checkout: Worktree, sha: str, at: _At) -> Landing | None:
        path = self._root / _CHECKOUT / at.target
        mainline = (
            ("-m", "1")
            if len(self.git_command(path, "rev-list", "--parents", "-n", "1", sha).split()) > _COMMIT_WITH_ONE_PARENT_FIELDS
            else ()
        )
        if self._try_git(path, "revert", "--no-edit", *mainline, sha) is None:
            conflicts = checkout.unmerged()
            self._try_git(path, "revert", "--abort")
            return at.end("conflict", reasons=conflicts)
        return self._after_revert(checkout, path, at)

    def _after_revert(self, checkout: Worktree, path: Path, at: _At) -> Landing | None:
        candidate = self._repo.commit(self.git_command(path, "rev-parse", "HEAD").strip())
        reasons = parse(self._repo.read_regular(at.base, POLICY_PATH)).holds(checkout.diff(at.base, candidate, cap=0).changes)
        if reasons:
            return at.end("held", reasons=reasons)
        gate = self._gate(path)
        if not gate.ok:
            return at.end("red", detail=gate.report)
        return self._publish(checkout, candidate, at)

    def _target(self) -> tuple[str, Sha, Policy]:
        self._repo.fetch("origin", refspecs=_target_spec("main"))
        policy = parse(self._repo.read_regular(self._repo.commit(_tracking("main")), POLICY_PATH))
        if policy.target != "main":
            self._repo.fetch("origin", refspecs=_target_spec(policy.target))
        return policy.target, self._repo.commit(_tracking(policy.target)), policy

    def _publish(self, checkout: Worktree, candidate: Sha, at: _At) -> Landing | None:
        match checkout.deliver(candidate, at.target, at.base):
            case Delivered():
                self._mark(candidate, f"{at.change}: gate passed on this commit before it became {at.target}")
                return at.end("landed", sha=candidate)
            case Moved():
                return None
            case other:
                return at.end("refused", detail=f"{type(other).__name__}: {getattr(other, 'tail', '')}".strip())

    def _checkout(self, target: str, base: Sha) -> Worktree:
        path = self._root / _CHECKOUT / target
        self._repo.exclude_locally([".yose/"])
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            return self._repo.add_worktree(path, base)
        checkout = self._repo.worktree(path)
        checkout.abort_merge()
        self._try_git(path, "revert", "--abort")
        checkout.reset(base, mode="hard")
        checkout.clean()
        return checkout

    def git_command(self, cwd: Path, *args: str) -> str:
        return subprocess.run(("git", *args), cwd=cwd, env=self.ambient, check=True, capture_output=True, text=True).stdout

    def _try_git(self, cwd: Path, *args: str) -> str | None:
        done = subprocess.run(("git", *args), cwd=cwd, env=self.ambient, check=False, capture_output=True, text=True)
        return done.stdout if done.returncode == 0 else None

    def _record(self, done: Landing) -> None:
        log = self._root / _LOG
        log.parent.mkdir(parents=True, exist_ok=True)
        row = asdict(done) | {"detail": "" if done.state == "red" else done.detail}
        with log.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"at": time.time(), **row}) + "\n")

    def _mark(self, sha: str, description: str) -> None:
        with contextlib.suppress(Exception):
            self._github.status(sha, description)

    def _tell(self, number: int, done: Landing) -> None:
        lines = [f"yose land: **{done.state}**" + (f" as {done.sha}" if done.sha else "")]
        lines += [f"- `{reason}`" for reason in done.reasons]
        with contextlib.suppress(Exception):
            self._github.comment(number, "\n".join(lines))


def _is_run_landing(row: object, sha: str) -> bool:
    if not isinstance(row, dict):
        return False
    return row.get("state") == "landed" and row.get("sha") == row.get("head") == sha and row.get("base") != sha


def _tracking(branch: str) -> str:
    return f"refs/remotes/origin/{branch}"


def _target_spec(branch: str) -> list[str]:
    return [f"+refs/heads/{branch}:{_tracking(branch)}"]


def _refusal(pr: PullRequest, policy: Policy, head: str, fetched: str) -> tuple[str, str] | None:
    if not policy.enabled:
        return "off", f"no enabled {POLICY_PATH} on {pr.base_ref}"
    if pr.base_ref != policy.target:
        return "rejected", f"the pull request targets {pr.base_ref}, the policy lands into {policy.target}"
    if pr.fork:
        return "rejected", "the pull request comes from another repository"
    if pr.state != "open" or pr.draft:
        return "rejected", "the pull request is a draft" if pr.draft else f"the pull request is {pr.state}"
    if not (pr.head_sha == head == fetched):
        return "rejected", f"the head moved: judged {head}, GitHub says {pr.head_sha}, fetched {fetched}"
    return None


def _message(pr: PullRequest) -> str:
    return "\n".join([f"Merge pull request #{pr.number} from {pr.head_ref}", "", pr.title, "", _TRAILER])
