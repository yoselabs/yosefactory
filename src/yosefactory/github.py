"""The little of GitHub a landing needs: read a pull request, leave a comment, mark a commit. Merging itself is a git push."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

__all__ = ["GhCli", "GitHub", "GitHubError", "PullRequest"]

type Run = Callable[[tuple[str, ...], Path], tuple[int, str]]


class GitHubError(Exception):
    """GitHub could not be asked, or its answer was not a pull request."""


@dataclass(frozen=True, slots=True)
class PullRequest:
    number: int
    state: str  # open | closed
    draft: bool
    base_ref: str
    head_ref: str
    head_sha: str
    title: str
    fork: bool = False  # the head branch lives in another repository


class GitHub(Protocol):
    def pull(self, number: int) -> PullRequest:
        """The pull request as it is now; :class:`GitHubError` when it cannot be read."""
        ...

    def comment(self, number: int, body: str) -> None:
        """Leave ``body`` on the pull request."""
        ...

    def changes_requested(self, number: int) -> tuple[str, ...]:
        """Who has a "changes requested" review standing on the pull request: their latest verdict, not dismissed or approved since."""
        ...

    def status(self, sha: str, description: str) -> None:
        """Mark commit ``sha`` with a success status ``yose/land``: the record on GitHub that the gate passed on it here."""
        ...


def _name(side: dict[str, object]) -> object:
    """The repository a side of a pull request lives in; None when GitHub names none (a deleted fork)."""
    repo = side.get("repo")
    return repo.get("full_name") if isinstance(repo, dict) else None


#: Variables that point ``gh`` at another repository or host than the checkout's own remote.
_REDIRECTS = ("GH_REPO", "GH_HOST")


def _run(argv: tuple[str, ...], cwd: Path) -> tuple[int, str]:
    env = {name: value for name, value in os.environ.items() if name not in _REDIRECTS}
    done = subprocess.run(argv, cwd=cwd, env=env, check=False, capture_output=True, text=True)
    return done.returncode, done.stdout if done.returncode == 0 else done.stderr


class GhCli:
    """GitHub through the ``gh`` command in ``repo``, which names the repository from the checkout's remote."""

    def __init__(self, repo: Path, *, run: Run = _run) -> None:
        self._repo = repo
        self._run = run

    def pull(self, number: int) -> PullRequest:
        raw = self._api(f"repos/{{owner}}/{{repo}}/pulls/{number}")
        try:
            found: dict[str, object] = json.loads(raw)
            base, head = found["base"], found["head"]
            if not isinstance(base, dict) or not isinstance(head, dict):
                raise TypeError(type(base).__name__)  # noqa: TRY301 - one place turns every malformed answer into GitHubError
            return PullRequest(
                number=number,
                state=str(found["state"]),
                draft=found["draft"] is True,
                base_ref=str(base["ref"]),
                head_ref=str(head["ref"]),
                head_sha=str(head["sha"]),
                title=str(found["title"]),
                fork=_name(head) != _name(base),
            )
        except (ValueError, KeyError, TypeError) as exc:
            message = f"unreadable pull request {number} ({type(exc).__name__}: {exc})"
            raise GitHubError(message) from exc

    def comment(self, number: int, body: str) -> None:
        self._api(f"repos/{{owner}}/{{repo}}/issues/{number}/comments", "-X", "POST", "-f", f"body={body}")

    def changes_requested(self, number: int) -> tuple[str, ...]:
        latest: dict[str, str] = {}
        for page in range(1, 11):
            raw = self._api(f"repos/{{owner}}/{{repo}}/pulls/{number}/reviews?per_page=100&page={page}")
            try:
                reviews: list[dict[str, object]] = json.loads(raw)
                for review in reviews:
                    user, state = review["user"], str(review["state"])
                    who = str(user["login"]) if isinstance(user, dict) else "ghost"
                    if state in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:  # a comment leaves a verdict standing
                        latest[who] = state
            except (ValueError, KeyError, TypeError) as exc:
                message = f"unreadable reviews of pull request {number} ({type(exc).__name__}: {exc})"
                raise GitHubError(message) from exc
            if len(reviews) < 100:
                break
        return tuple(sorted(who for who, state in latest.items() if state == "CHANGES_REQUESTED"))

    def status(self, sha: str, description: str) -> None:
        fields = ("-f", "state=success", "-f", "context=yose/land", "-f", f"description={description[:140]}")
        self._api(f"repos/{{owner}}/{{repo}}/statuses/{sha}", "-X", "POST", *fields)

    def _api(self, path: str, *args: str) -> str:
        code, out = self._run(("gh", "api", path, *args), self._repo)
        if code != 0:
            message = f"gh api {path} failed: {out.strip()[-400:]}"
            raise GitHubError(message)
        return out
