from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

from yosefactory.feature.gitrun import git

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["BaseUnreadableError", "fetch_base", "real_base", "tracking"]

_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
_SHA = re.compile(r"[0-9a-f]{40}")
_EVERY_S = 60.0
_fetched: dict[tuple[str, str], float] = {}


class BaseUnreadableError(RuntimeError):
    pass


def _branch(base: str) -> str:
    name = base or "main"
    if not _BRANCH.fullmatch(name) or ".." in name:
        message = f"the feature's base {name!r} is not a plain branch name"
        raise BaseUnreadableError(message)
    return name


def tracking(base: str) -> str:
    return f"origin/{_branch(base)}"


def fetch_base(repo: Path, base: str, *, every: float = 0.0, clock: float | None = None) -> None:
    name = _branch(base)
    now = time.monotonic() if clock is None else clock
    key = (str(repo), name)
    if every and key in _fetched and now - _fetched[key] < every:
        return
    done = git(repo, "fetch", "-q", "origin", f"+refs/heads/{name}:refs/remotes/origin/{name}", check=False)
    if done.returncode != 0:
        message = f"cannot fetch origin/{name}, so the feature cannot be compared with it: {done.stderr.strip()[:200] or 'no reason given'}"
        raise BaseUnreadableError(message)
    _fetched[key] = now


def real_base(repo: Path, base: str, tip: str, *, fetch: bool = True) -> str:
    if fetch:
        fetch_base(repo, base)
    found = git(repo, "merge-base", tip, tracking(base), check=False).stdout.strip()
    if not _SHA.fullmatch(found):
        message = f"cannot tell where the feature started: no common commit with {tracking(base)}"
        raise BaseUnreadableError(message)
    return found
