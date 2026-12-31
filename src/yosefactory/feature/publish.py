from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from yosefactory.feature.gitrun import git
from yosefactory.feature.intents import comments_of
from yosefactory.feature.jsonx import JsonError, text
from yosefactory.feature.shaping.words import leaks, tokens

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from yosefactory.feature.model import Spec
    from yosefactory.feature.record import Feature, Record

__all__ = [
    "Gh",
    "Leaks",
    "PublishFailedError",
    "PublishRefusedError",
    "Published",
    "Publisher",
    "Publishes",
    "enabled_on",
    "gitleaks",
    "private_words",
    "repeats",
    "scan",
    "slug_of",
    "title_of",
]

EXPOSED = "refs/yose/feature/"
MAX_SCANNED = 20_000_000
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_SLUG = re.compile(r"(?:https://[^/@]*github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+?)(?:\.git)?/?")
_BODY_POINTS = 40
_MIN_QUOTED = 4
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
    def publish(self, feature: Feature, spec: Spec | None, unshown: Sequence[str] = (), private: Sequence[str] = (), /) -> Published: ...


def private_words(record: Record) -> list[str]:
    out = [*record.sources(), record.feature_json().title]
    out += [q.answer for q in record.questions() if q.answer]
    for row in record.intents():
        out += [text(row, "text"), text(row, "value")]
        try:
            out += [text(c, "text") for c in comments_of(row)] if text(row, "kind") == "send_back" else []
        except JsonError:
            continue
    return [t for t in out if t.strip()]


type Gh = Callable[[Sequence[str], str], tuple[int, str]]


type Leaks = Callable[[Path, str, str], str]
_GITLEAKS_TIMEOUT_S = 600.0
_CONFIG = ".config/gitleaks.toml"


def gitleaks(repo: Path, base: str, tip: str) -> str:
    found = shutil.which("gitleaks")
    if found is None:
        message = "gitleaks is not installed (pinned in .config/mise.toml), so nothing was published; run `just tools`"
        raise PublishFailedError(message)
    config = git(repo, "show", f"{base}:{_CONFIG}", check=False)
    with tempfile.TemporaryDirectory() as scratch:
        argv = [
            found,
            "git",
            "--no-banner",
            "--no-color",
            "--redact",
            "--log-level",
            "error",
            "--exit-code",
            "1",
            "--log-opts",
            f"{base}..{tip}",
        ]
        if config.returncode == 0:
            path = Path(scratch) / "gitleaks.toml"
            path.write_text(config.stdout, encoding="utf-8")
            argv += ["--config", str(path)]
        try:
            done = subprocess.run([*argv, str(repo)], capture_output=True, text=True, timeout=_GITLEAKS_TIMEOUT_S, check=False, cwd=scratch)
        except (OSError, subprocess.TimeoutExpired) as exc:
            message = "gitleaks could not run to the end, so nothing was published"
            raise PublishFailedError(message) from exc
    if done.returncode == 0:
        return ""
    if done.returncode == 1:
        return "gitleaks reported a possible secret"
    message = f"gitleaks failed (exit {done.returncode}), so nothing was published"
    raise PublishFailedError(message)


class Publisher:
    def __init__(self, repo: Path, gh: Gh, slug: Callable[[str], str] = slug_of, leaks: Leaks = gitleaks) -> None:
        self.repo = repo
        self.gh = gh
        self.slug = slug
        self.leaks = leaks

    def publish(self, feature: Feature, spec: Spec | None, unshown: Sequence[str] = (), private: Sequence[str] = ()) -> Published:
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
        title, body = title_of(feature, spec), body_of(feature, spec, unshown)
        self._clean(base, tip, (title, body), private)
        branch = f"yose/feature/{feature.id}"
        url = git(self.repo, "remote", "get-url", "origin", check=False).stdout.strip()
        slug = self.slug(url)
        self._push(tip, branch)
        return Published(tip, branch, self._open(slug, branch, feature, spec, unshown))

    def _clean(self, base: str, tip: str, outgoing: Sequence[str], private: Sequence[str]) -> None:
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
        messages = git(self.repo, "log", "--format=%B", f"{base}..{tip}", check=False).stdout
        if repeats(" ".join((*outgoing, messages)), private):
            message = "not published: the title, the description or a commit message repeats the owner's own words"
            raise PublishRefusedError(message)
        if said := self.leaks(self.repo, base, tip):
            message = f"not published: {said}"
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
        title = title_of(feature, spec)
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


def title_of(feature: Feature, spec: Spec | None) -> str:
    return (" ".join(spec.title.split()) if spec and spec.title else feature.id)[:_TITLE]


def repeats(outgoing: str, private: Sequence[str]) -> bool:
    if leaks(outgoing, private):
        return True
    flat = " ".join(tokens(outgoing))
    return any(len(words) >= _MIN_QUOTED and " ".join(words) in flat for words in map(tokens, private))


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
