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
    pass


@dataclass(frozen=True, slots=True)
class PullRequest:
    number: int
    state: str
    draft: bool
    base_ref: str
    head_ref: str
    head_sha: str
    title: str
    fork: bool = False


class GitHub(Protocol):
    def pull(self, number: int) -> PullRequest: ...

    def comment(self, number: int, body: str) -> None: ...

    def changes_requested(self, number: int) -> tuple[str, ...]: ...

    def status(self, sha: str, description: str) -> None: ...


def _name(side: dict[str, object]) -> object:
    repo = side.get("repo")
    values: dict[str, object] = repo if isinstance(repo, dict) else {}
    return values.get("full_name")


_REDIRECTS = ("GH_REPO", "GH_HOST", "YOSE_LAND_SSH_KEY")
_REVIEWS_PER_PAGE = 100


def _run(argv: tuple[str, ...], cwd: Path) -> tuple[int, str]:
    env = {name: value for name, value in os.environ.items() if name not in _REDIRECTS}
    done = subprocess.run(argv, cwd=cwd, env=env, check=False, capture_output=True, text=True)
    return done.returncode, done.stdout if done.returncode == 0 else done.stderr


def _pull_request(number: int, found: dict[str, object]) -> PullRequest:
    base, head = found["base"], found["head"]
    if not isinstance(base, dict) or not isinstance(head, dict):
        raise TypeError(type(base).__name__)
    base_values: dict[str, object] = base
    head_values: dict[str, object] = head
    return PullRequest(
        number=number,
        state=str(found["state"]),
        draft=found["draft"] is True,
        base_ref=str(base_values["ref"]),
        head_ref=str(head_values["ref"]),
        head_sha=str(head_values["sha"]),
        title=str(found["title"]),
        fork=_name(head) != _name(base),
    )


def _record_review_verdicts(latest: dict[str, str], reviews: list[dict[str, object]]) -> None:
    for review in reviews:
        user, state = review["user"], str(review["state"])
        user_values: dict[str, object] = user if isinstance(user, dict) else {}
        who = str(user_values["login"]) if isinstance(user, dict) else "ghost"
        if state in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
            latest[who] = state


class GhCli:
    def __init__(self, repo: Path, *, run: Run = _run) -> None:
        self._repo = repo
        self._run = run

    def pull(self, number: int) -> PullRequest:
        raw = self._api(f"repos/{{owner}}/{{repo}}/pulls/{number}")
        try:
            found: dict[str, object] = json.loads(raw)
            return _pull_request(number, found)
        except (ValueError, KeyError, TypeError) as exc:
            message = f"unreadable pull request {number} ({type(exc).__name__}: {exc})"
            raise GitHubError(message) from exc

    def ready(self, number: int) -> None:
        code, out = self._run(("gh", "pr", "ready", str(number)), self._repo)
        if code != 0:
            message = f"could not mark PR ready: {out[-400:]}"
            raise GitHubError(message)

    def comment(self, number: int, body: str) -> None:
        self._api(f"repos/{{owner}}/{{repo}}/issues/{number}/comments", "-X", "POST", "-f", f"body={body}")

    def changes_requested(self, number: int) -> tuple[str, ...]:
        latest: dict[str, str] = {}
        for page in range(1, 11):
            raw = self._api(f"repos/{{owner}}/{{repo}}/pulls/{number}/reviews?per_page=100&page={page}")
            try:
                reviews: list[dict[str, object]] = json.loads(raw)
                _record_review_verdicts(latest, reviews)
            except (ValueError, KeyError, TypeError) as exc:
                message = f"unreadable reviews of pull request {number} ({type(exc).__name__}: {exc})"
                raise GitHubError(message) from exc
            if len(reviews) < _REVIEWS_PER_PAGE:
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
