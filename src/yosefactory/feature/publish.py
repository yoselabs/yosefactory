from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from yosefactory.feature.gitrun import git

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from yosefactory.feature.model import Spec
    from yosefactory.feature.record import Feature

__all__ = ["Gh", "PublishFailedError", "PublishRefusedError", "Published", "Publisher", "Publishes", "enabled_on", "scan", "slug_of"]

EXPOSED = "refs/yose/feature/"
MAX_SCANNED = 20_000_000
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_SLUG = re.compile(r"(?:https://[^/@]*github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+?)(?:\.git)?/?")
_BODY_POINTS = 40
_TITLE = 100
_SHOWN = 200

_SECRETS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("a private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("an Anthropic key", re.compile(r"sk-ant-[A-Za-z0-9_-]{16,}")),
    ("an OpenAI-style key", re.compile(r"\bsk-[A-Za-z0-9]{32,}")),
    ("a GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("an AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("a Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("a Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("a JSON web token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("a credential in a URL", re.compile(r"https?://[^/\s:@]+:[^/\s:@]{6,}@")),
    (
        "a secret assigned in text",
        re.compile(r"(?i)\b(?:api[_-]?key|secret|token|passwd|password)\b[\"']?\s*[:=]\s*[\"'][A-Za-z0-9/+_=.-]{20,}[\"']"),
    ),
)


class PublishRefusedError(Exception):
    pass


class PublishFailedError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Published:
    tip: str
    branch: str
    url: str


def scan(text: str) -> list[str]:
    return sorted({label for label, pattern in _SECRETS if pattern.search(text)})


def slug_of(url: str) -> str:
    found = _SLUG.fullmatch(url.strip())
    if found is None:
        message = "origin is not a GitHub repository this step can open a pull request on"
        raise PublishRefusedError(message)
    return found[1]


def enabled_on(repo: Path, base: str) -> bool:
    shown = git(repo, "show", f"{base or 'origin/main'}:yose.toml", check=False)
    if shown.returncode != 0:
        return False
    try:
        table = tomllib.loads(shown.stdout).get("publish", {})
    except ValueError:
        return False
    return isinstance(table, dict) and table.get("on_accept") is True


class Publishes(Protocol):
    def publish(self, feature: Feature, spec: Spec | None, unshown: Sequence[str] = (), /) -> Published: ...


type Gh = Callable[[Sequence[str], str], tuple[int, str]]


class Publisher:
    def __init__(self, repo: Path, gh: Gh, slug: Callable[[str], str] = slug_of) -> None:
        self.repo = repo
        self.gh = gh
        self.slug = slug

    def publish(self, feature: Feature, spec: Spec | None, unshown: Sequence[str] = ()) -> Published:
        tip = feature.approved_tip
        if not _SHA.fullmatch(tip):
            message = "no accepted commit to publish"
            raise PublishRefusedError(message)
        exposed = git(self.repo, "rev-parse", "--verify", f"{EXPOSED}{feature.id}", check=False).stdout.strip()
        if exposed != tip:
            message = "the feature moved after it was accepted; accept the new commit"
            raise PublishRefusedError(message)
        base = git(self.repo, "merge-base", tip, feature.base or "origin/main", check=False).stdout.strip()
        if not _SHA.fullmatch(base):
            message = "cannot tell where the feature started"
            raise PublishRefusedError(message)
        self._clean(base, tip)
        branch = f"yose/feature/{feature.id}"
        url = git(self.repo, "remote", "get-url", "origin", check=False).stdout.strip()
        slug = self.slug(url)
        self._push(tip, branch)
        return Published(tip, branch, self._open(slug, branch, feature, spec, unshown))

    def _clean(self, base: str, tip: str) -> None:
        shown = git(self.repo, "log", "--no-color", "--format=commit %H%n%an <%ae>%n%B", "-p", f"{base}..{tip}", check=False)
        if shown.returncode != 0:
            message = "cannot read the commits to publish"
            raise PublishFailedError(message)
        if len(shown.stdout) > MAX_SCANNED:
            message = "the change is too large to scan for secrets, so it is not published"
            raise PublishRefusedError(message)
        found = scan(shown.stdout)
        if found:
            message = f"not published: the commits (messages included) look like they hold {', '.join(found)}"
            raise PublishRefusedError(message)

    def _push(self, tip: str, branch: str) -> None:
        there = git(self.repo, "ls-remote", "origin", f"refs/heads/{branch}", check=False)
        if there.returncode != 0:
            message = "cannot reach origin"
            raise PublishFailedError(message)
        if there.stdout.split()[:1] == [tip]:
            return
        if there.stdout.strip():
            message = f"{branch} already exists on origin at another commit; nothing was overwritten"
            raise PublishRefusedError(message)
        pushed = git(self.repo, "push", "origin", f"{tip}:refs/heads/{branch}", check=False)
        if pushed.returncode != 0:
            message = "the push to origin failed"
            raise PublishFailedError(message)

    def _open(self, slug: str, branch: str, feature: Feature, spec: Spec | None, unshown: Sequence[str]) -> str:
        owner = slug.split("/", 1)[0]
        code, out = self.gh(
            (
                "api",
                "-X",
                "GET",
                f"repos/{slug}/pulls",
                "-f",
                f"head={owner}:{branch}",
                "-f",
                "state=open",
                "--jq",
                ".[0].html_url // empty",
            ),
            "",
        )
        if code != 0:
            message = "cannot look for an existing pull request"
            raise PublishFailedError(message)
        if out.strip():
            return out.strip()
        title = (" ".join(spec.title.split()) if spec and spec.title else feature.id)[:_TITLE]
        code, out = self.gh(
            (
                "api",
                "-X",
                "POST",
                f"repos/{slug}/pulls",
                "-f",
                f"title={title}",
                "-f",
                f"head={branch}",
                "-f",
                "base=main",
                "-F",
                "body=@-",
                "--jq",
                ".html_url",
            ),
            body_of(feature, spec, unshown),
        )
        if code != 0 or not out.strip():
            message = "the pull request could not be opened"
            raise PublishFailedError(message)
        return out.strip()


def body_of(feature: Feature, spec: Spec | None, unshown: Sequence[str] = ()) -> str:
    lines = [
        f"Feature {feature.id}, accepted by the owner at {feature.approved_tip[:12]}.",
        "The factory opened this pull request and merges nothing.",
    ]
    if unshown:
        lines += ["", "## Not reviewed visually", "The owner accepted this without being able to see these parts:"]
        lines += [f"- {' '.join(part.split())[:_SHOWN]}" for part in unshown]
    if spec and spec.points:
        lines += ["", "## What it should do"]
        lines += [f"- {' '.join(p.text.split())[:_SHOWN]} ({p.proof})" for p in spec.points[:_BODY_POINTS]]
    return "\n".join(lines) + "\n"
