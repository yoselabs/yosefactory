"""Land a pull request on the owner's behalf: one at a time, the exact commit the gate passed, never forced.

A landing builds the merge of the pull request's head into the current tip of the target in a checkout of its own, runs the repo's
gate on that merge, and pushes that very commit as a fast-forward. The push succeeds only while the target is still the tip the
merge was built on, so what lands is what was checked. When the target moved, the merge is built and checked again. GitHub marks
the pull request merged because its head became part of the target.

Nothing here decides with a model, and nothing lands unless the policy on the target branch says so (``land_policy``).

The lander works in a clone of its own. A repository that holds slots is shared with the agents that run in them: its config,
hooks and refs are theirs to write, and git obeys all three. So the lander refuses such a repository, reads no replacement
refs, and pushes only to the place it fetched the policy from.
"""

from __future__ import annotations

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

from yosefactory.github import GitHub, GitHubError, PullRequest
from yosefactory.land_policy import POLICY_PATH, PolicyError, parse

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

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
    ) -> None:
        self._root = repo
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
        return self._queued(f"#{number}", head, lambda: self._land(number, head), tell=number)

    def undo(self, sha: str) -> Landing:
        """Take the commit ``sha`` that this factory landed back out of the target with a revert that passes the gate.

        ``sha`` is the full id of a landing's merge commit; anything else on the target is the owner's to revert. A revert that
        conflicts, fails the gate, or touches what the policy holds is not pushed.
        """
        change = f"undo {sha[:12]}"
        return self._queued(change, "", lambda: self._undo(sha, change))

    def _queued(self, change: str, head: str, work: Callable[[], Landing], *, tell: int | None = None) -> Landing:
        try:
            self._own_clone()
            with self._leases.acquire("land", 1, timeout=self._wait_s, label=change):
                done = work()
        except LeaseTimeoutError:
            done = Landing("busy", change, head)
        except (GitHubError, PolicyError, ValueError) as exc:
            done = Landing("rejected", change, head, detail=str(exc))
        self._record(done)
        if tell is not None and done.state not in {"off", "busy"}:
            self._tell(tell, done)
        return done

    def _own_clone(self) -> None:
        """Refuse a repository agents can write, and one that would push somewhere other than where it fetches."""
        foreign = [str(w.path) for w in self._repo.worktrees() if not w.is_main and not w.path.is_relative_to(self._root / _CHECKOUT)]
        if foreign or (self._root / ".yose" / "slots").exists():
            message = "this repository holds slots or other worktrees; landing runs only in a clone of its own"
            raise ValueError(message)
        fetch, push = self._repo.remote_urls("origin"), self._repo.remote_push_urls("origin")
        if len(fetch) != 1 or len(push) != 1 or _place(fetch[0]) != _place(push[0]):
            message = f"origin fetches from {', '.join(fetch)} and pushes to {', '.join(push)}; they must be one place"
            raise ValueError(message)

    def _land(self, number: int, head: str) -> Landing:
        pr = self._github.pull(number)
        pin = f"refs/yose/land/pr-{number}"
        for _ in range(_ROUNDS):
            self._repo.fetch("origin", refspecs=[f"+refs/pull/{number}/head:{pin}", *_target_spec(pr.base_ref)])
            at = _At(f"#{number}", head, pr.base_ref, self._repo.commit(_tracking(pr.base_ref)))
            policy = parse(self._repo.read_regular(at.base, POLICY_PATH))
            refusal = _refusal(pr, policy, head, self._repo.commit(pin))
            if refusal is not None:
                return at.end(refusal[0], detail=refusal[1])
            checkout = self._checkout(at.target, at.base)
            changes = checkout.diff(self._repo.merge_base(at.base, head) or at.base, head, cap=0).changes
            asked = tuple(f"changes requested by {who}" for who in self._github.changes_requested(number))
            reasons = (*asked, *policy.holds(changes))
            if not changes:
                return at.end("rejected", detail="the pull request changes nothing")
            if reasons:
                return at.end("held", reasons=reasons)
            done = self._merge(checkout, at, _message(pr))
            if done is not None:
                return done
        return Landing("moved", f"#{number}", head, detail=f"{pr.base_ref} changed during {_ROUNDS} attempts")

    def _merge(self, checkout: Worktree, at: _At, message: str) -> Landing | None:
        """Build the merge, check it, publish it; None when the target moved and the caller starts again."""
        started = checkout.start_merge(at.head)
        if not isinstance(started, MergeStarted):
            return at.end("rejected", detail="the target already holds this head")
        if started.conflicts:
            checkout.abort_merge()
            return at.end("conflict", reasons=started.conflicts)
        candidate = checkout.finish_merge(message)
        path = self._root / _CHECKOUT / at.target
        gate = self._gate(path)
        if not gate.ok:
            checkout.reset(at.base, mode="hard")
            if not self._gate(path).ok:
                return at.end("base_red", detail=f"{at.target} fails the gate without this change")
            return at.end("red", detail=gate.report)
        return self._publish(checkout, candidate, at)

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
            if _TRAILER not in self._git(self._root, "log", "-1", "--format=%B", sha).splitlines():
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
        try:
            self._github.status(sha, description)
        except GitHubError:
            return  # an audit mark; the landing stands without it

    def _tell(self, number: int, done: Landing) -> None:
        """Comment the state and its reasons (paths, written by us). No gate output and no free text leaves this machine."""
        lines = [f"yose land: **{done.state}**" + (f" as {done.sha}" if done.sha else "")]
        lines += [f"- `{reason}`" for reason in done.reasons]
        try:
            self._github.comment(number, "\n".join(lines))
        except GitHubError:
            return  # the landing already happened or not; the log has it


def _place(url: str) -> str:
    """Where a remote URL points, whatever the transport: ``https://github.com/a/b.git`` and ``git@github.com:a/b`` are one place."""
    rest = re.sub(r"^[a-z+]+://", "", url.strip())
    rest = re.sub(r"^[^/@]+@", "", rest)
    rest = re.sub(r"^([^/:]+):(?!\d+/)", r"\1/", rest)
    return rest.removesuffix("/").removesuffix(".git").casefold()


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
