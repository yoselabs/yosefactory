"""Land a pull request on the owner's behalf: one at a time, the exact commit the gate passed, never forced.

A landing builds the merge of the pull request's head into the current tip of the target in a checkout of its own, runs the repo's
gate on that merge, and pushes that very commit as a fast-forward. Several ready pull requests land as one batch: each is merged
on top of the last, the gate runs once on the whole, and a red batch is bisected to the pull request that broke it, which is
taken out before the rest is checked again. The push succeeds only while the target is still the tip the
merge was built on, so what lands is what was checked. When the target moved, the merge is built and checked again. GitHub marks
the pull request merged because its head became part of the target.

Nothing here decides with a model, and nothing lands unless the policy on the target branch says so (``land_policy``).

The lander works in a clone of its own. A repository that holds slots is shared with the agents that run in them: its config,
hooks and refs are theirs to write, and git obeys all three. So the lander refuses such a repository, reads no replacement
refs, and pushes only to the place it fetched the policy from.
"""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import time
from dataclasses import asdict, dataclass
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
_TRAILER = "Landed-by: yose land"
_FULL_SHA = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True, slots=True)
class GateRun:
    ok: bool
    report: str = ""


@dataclass(frozen=True, slots=True)
class Landing:
    """How one landing (or undo) ended.

    ``state``: ``landed`` | ``off`` (no policy allows it) | ``held`` (the owner decides; ``reasons`` say why) | ``rejected`` (the
    request does not hold; nothing was tried) | ``conflict`` (``reasons`` are the files) | ``red`` (the gate failed on the merge;
    ``detail`` is its report) | ``base_red`` (the target itself fails the gate) | ``moved`` (the target kept changing) |
    ``refused`` (the remote would not take the push) | ``busy`` (another landing held the queue for too long).
    """

    state: str
    change: str
    head: str = ""
    base: str = ""
    sha: str = ""
    reasons: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True, slots=True)
class _At:
    """One attempt: the change, its judged head, and the target tip the attempt was built on."""

    change: str
    head: str
    target: str
    base: Sha

    def end(self, state: str, *, sha: str = "", reasons: tuple[str, ...] = (), detail: str = "") -> Landing:
        return Landing(state, self.change, self.head, self.base, sha, reasons, detail)


@dataclass(frozen=True, slots=True)
class _Merged:
    """A pull request merged in the landing checkout: ``sha`` is its merge commit on top of the ones before it."""

    at: _At
    pr: PullRequest
    sha: Sha


class Lander:
    """Landings into one repository. ``gate`` runs the repo's gate in a checkout; ``ambient`` is the environment git starts from.

    Git runs hardened (no hook, no fsmonitor): an agent in a slot can write the config and hooks every checkout shares.
    """

    def __init__(
        self,
        repo: Path,
        *,
        github: GitHub,
        gate: Callable[[Path], GateRun],
        ambient: Mapping[str, str],
        wait_s: float = 3600,
        configure_git: Callable[[Mapping[str, str]], Mapping[str, str]] | None = None,
    ) -> None:
        self._root = repo
        ambient = for_repo(ambient)
        if configure_git is not None:
            ambient = configure_git(ambient)
        self._ambient = {**ambient, **git_porcelain.hardened_env(ambient), "GIT_NO_REPLACE_OBJECTS": "1"}
        self._repo: Repo = git_porcelain.RealRepo(repo, ambient=self._ambient)
        self._github = github
        self._gate = gate
        self._leases = Leases(repo / _LEASES)
        self._wait_s = wait_s

    def land(self, number: int, head: str) -> Landing:
        """Land pull request ``number`` if its head is still ``head``, the commit that was judged.

        A change the policy holds is never landed here, whoever asks: the owner merges it themselves.
        """
        return self.land_many([(number, head)])[0]

    def land_many(self, requests: Sequence[tuple[int, str]]) -> tuple[Landing, ...]:
        """Land the pull requests ``(number, judged head)`` as one batch, in the order given; one outcome each, in that order.

        Every rule of a single landing holds for each of them. Those that may land are merged one on top of the other and the
        gate runs once on the last merge. When it fails, the gate is run on halves of the batch until the first pull request
        that breaks it is known; that one is ``red``, and the rest is merged again without it and checked again.
        """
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

    def undo(self, sha: str) -> Landing:
        """Take the commit ``sha`` that this factory landed back out of the target with a revert that passes the gate.

        ``sha`` is the full id of a landing's merge commit; anything else on the target is the owner's to revert. A revert that
        conflicts, fails the gate, or touches what the policy holds is not pushed.
        """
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
        """Why this pull request is not merged into the batch; None when it may be."""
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
        """Merge, check and publish the ready ones, writing each outcome into ``done``; False when the target moved."""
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
        """Each ready head merged on top of the last, from the base; one that does not apply is left out with its outcome."""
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
        """The part of ``chain`` whose last merge passes the gate, after taking out each pull request that breaks it."""
        while chain:
            path, at = self._root / _CHECKOUT / chain[0].at.target, chain[0].at

            def gate_at(rev: str, path: Path = path) -> GateRun:
                checkout.reset(rev, mode="hard")
                return self._gate(path)

            whole = gate_at(chain[-1].sha)
            if whole.ok:
                return chain
            low, high, report = 0, len(chain) - 1, whole.report  # the first red merge is in chain[low..high]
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
            if not policy.enabled:
                return at.end("off")
            if _FULL_SHA.fullmatch(sha) is None:
                return at.end("rejected", detail="undo takes the full id of a landed commit")
            if self._repo.tree(f"{sha}^{{commit}}") is None or not (sha == base or self._repo.is_ancestor(sha, base)):
                return at.end("rejected", detail=f"{target} does not hold this commit")
            landings = self._git(self._root, "rev-list", "--first-parent", "--merges", base).split()
            if sha not in landings or _TRAILER not in self._git(self._root, "log", "-1", "--format=%B", sha).splitlines():
                return at.end("rejected", detail="not a commit this factory landed; the owner reverts it")
            done = self._revert(self._checkout(target, base), sha, at)
            if done is not None:
                return done
        return Landing("moved", change, detail=f"the target changed during {_ROUNDS} attempts")

    def _revert(self, checkout: Worktree, sha: str, at: _At) -> Landing | None:
        path = self._root / _CHECKOUT / at.target
        mainline = ("-m", "1") if len(self._git(path, "rev-list", "--parents", "-n", "1", sha).split()) > 2 else ()
        if self._try_git(path, "revert", "--no-edit", *mainline, sha) is None:
            conflicts = checkout.unmerged()
            self._try_git(path, "revert", "--abort")
            return at.end("conflict", reasons=conflicts)
        candidate = self._repo.commit(self._git(path, "rev-parse", "HEAD").strip())
        reasons = parse(self._repo.read_regular(at.base, POLICY_PATH)).holds(checkout.diff(at.base, candidate, cap=0).changes)
        if reasons:
            return at.end("held", reasons=reasons)
        gate = self._gate(path)
        if not gate.ok:
            return at.end("red", detail=gate.report)
        return self._publish(checkout, candidate, at)

    def _target(self) -> tuple[str, Sha, Policy]:
        """The policy's target, its fetched tip, and the policy read there (first from ``main``, which names the target)."""
        self._repo.fetch("origin", refspecs=_target_spec("main"))
        policy = parse(self._repo.read_regular(self._repo.commit(_tracking("main")), POLICY_PATH))
        if policy.target != "main":
            self._repo.fetch("origin", refspecs=_target_spec(policy.target))
        return policy.target, self._repo.commit(_tracking(policy.target)), policy

    def _publish(self, checkout: Worktree, candidate: Sha, at: _At) -> Landing | None:
        """Push exactly ``candidate`` as a fast-forward of the base; None when the target moved and the caller builds again."""
        match checkout.deliver(candidate, at.target, at.base):
            case Delivered():
                self._mark(candidate, f"{at.change}: gate passed on this commit before it became {at.target}")
                return at.end("landed", sha=candidate)
            case Moved():
                return None
            case other:
                return at.end("refused", detail=f"{type(other).__name__}: {getattr(other, 'tail', '')}".strip())

    def _checkout(self, target: str, base: Sha) -> Worktree:
        """The landing checkout for ``target`` at ``base``: a worktree no task runs in, so a recycled slot takes nothing with it."""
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

    def _git(self, cwd: Path, *args: str) -> str:
        return subprocess.run(("git", *args), cwd=cwd, env=self._ambient, check=True, capture_output=True, text=True).stdout

    def _try_git(self, cwd: Path, *args: str) -> str | None:
        """git's output, or None when it failed."""
        done = subprocess.run(("git", *args), cwd=cwd, env=self._ambient, check=False, capture_output=True, text=True)
        return done.stdout if done.returncode == 0 else None

    def _record(self, done: Landing) -> None:
        """Append the outcome to the log. A gate report stays out: it is whatever the checked code printed."""
        log = self._root / _LOG
        log.parent.mkdir(parents=True, exist_ok=True)
        row = asdict(done) | {"detail": "" if done.state == "red" else done.detail}
        with log.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"at": time.time(), **row}) + "\n")

    def _mark(self, sha: str, description: str) -> None:
        with contextlib.suppress(Exception):  # the push is done: whatever the mark does, the landing must still reach the log
            self._github.status(sha, description)

    def _tell(self, number: int, done: Landing) -> None:
        """Comment the state and its reasons (paths, written by us). No gate output and no free text leaves this machine."""
        lines = [f"yose land: **{done.state}**" + (f" as {done.sha}" if done.sha else "")]
        lines += [f"- `{reason}`" for reason in done.reasons]
        with contextlib.suppress(Exception):  # the outcome is in the log; a comment that fails changes nothing
            self._github.comment(number, "\n".join(lines))


def _tracking(branch: str) -> str:
    return f"refs/remotes/origin/{branch}"


def _target_spec(branch: str) -> list[str]:
    return [f"+refs/heads/{branch}:{_tracking(branch)}"]


def _refusal(pr: PullRequest, policy: Policy, head: str, fetched: str) -> tuple[str, str] | None:
    """Why this request is not tried at all: (state, detail)."""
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
