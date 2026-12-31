from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, TypeGuard

from yosefactory.protected import protected

if TYPE_CHECKING:
    from collections.abc import Iterable

    from git_porcelain import Change

__all__ = ["FACTORY", "OFF", "POLICY_PATH", "TESTS", "Policy", "PolicyError", "parse"]

POLICY_PATH = "yose.toml"
_TABLE = "land"


FACTORY = (
    "workflows/*",
    "prompts/*",
    "skills/*",
    "*/yosefactory/land.py",
    "*/yosefactory/land_policy.py",
    "*/yosefactory/protected.py",
    "*/yosefactory/github.py",
    "*/yosefactory/verify.py",
    "*/yosefactory/adapters.py",
    "*/yosefactory/agent.py",
    "*/yosefactory/app.py",
    "*/yosefactory/bootstrap.py",
    "*/yosefactory/box.py",
    "*/yosefactory/executors.py",
    "*/yosefactory/flow.py",
    "*/yosefactory/git_env.py",
    "*/yosefactory/writers.py",
    "*/yosefactory/git_view.py",
    "*/yosefactory/git_view.py",
    "*/yosefactory/land_guard.py",
    "*/yosefactory/place.py",
    "*/yosefactory/prior.py",
    "*/yosefactory/proc.py",
    "*/yosefactory/publish.py",
    "*/yosefactory/feature/publish.py",
    "*/yosefactory/repo_box.py",
    "*/yosefactory/runner.py",
    "*/yosefactory/slots.py",
    "*/yosefactory/steps.py",
    "*/yosefactory/serve/landing.py",
    "*/yosefactory/case.py",
    "*/yosefactory/install.py",
    "*/yosefactory/resume.py",
    "*/yosefactory/loop/*",
)


TESTS = ("tests/*", "test/*")
_MAX_LINES = 600
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*")


class PolicyError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Policy:
    enabled: bool = False
    target: str = "main"
    ask: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    max_lines: int = _MAX_LINES

    def holds(self, changes: Iterable[Change]) -> tuple[str, ...]:

        reasons: list[str] = []
        lines = 0
        for change in changes:
            lines += change.added + change.deleted
            if protected(change.path) or _matches(change.path, (*FACTORY, *self.ask)):
                reasons.append(f"{change.path}: a path the owner decides")
            elif change.kind != "A" and _matches(change.path, (*TESTS, *self.tests)):
                reasons.append(f"{change.path}: an existing test {'removed' if change.kind == 'D' else 'changed'}")
            elif change.kind != "D" and change.added == change.deleted == 0:
                reasons.append(f"{change.path}: no countable lines (binary, empty or a mode change)")
        if lines > self.max_lines:
            reasons.append(f"{lines} changed lines, over the limit of {self.max_lines}")
        return tuple(reasons)


OFF = Policy()


def _matches(path: str, patterns: Iterable[str]) -> bool:
    folded = path.casefold()
    return any(fnmatchcase(folded, pattern.casefold()) for pattern in patterns)


def _patterns(raw: dict[str, object], key: str) -> tuple[str, ...]:
    value = raw.get(key, [])
    if not _pattern_list(value):
        message = f"{key} must be a list of patterns"
        raise PolicyError(message)
    return tuple(str(item) for item in value)


def parse(data: bytes | None) -> Policy:

    if data is None:
        return OFF
    try:
        raw = tomllib.loads(data.decode("utf-8")).get(_TABLE, {})
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        message = f"unreadable policy ({exc})"
        raise PolicyError(message) from exc
    if not isinstance(raw, dict):
        message = f"[{_TABLE}] must be a table"
        raise PolicyError(message)
    unknown = sorted(set(raw) - {"enabled", "target", "ask", "tests", "max_lines"})
    if unknown:
        message = f"unknown [{_TABLE}] keys: {', '.join(unknown)}"
        raise PolicyError(message)
    fields: dict[str, object] = raw
    raw = fields
    enabled, target, max_lines = raw.get("enabled", False), raw.get("target", "main"), raw.get("max_lines", _MAX_LINES)
    if not isinstance(enabled, bool) or not isinstance(target, str) or not isinstance(max_lines, int) or isinstance(max_lines, bool):
        message = "enabled must be true or false, target a branch name, max_lines a number"
        raise PolicyError(message)
    if _BRANCH.fullmatch(target) is None or ".." in target:
        message = f"target is not a branch name: {target!r}"
        raise PolicyError(message)
    return Policy(enabled, target, _patterns(raw, "ask"), _patterns(raw, "tests"), max_lines)


def _pattern_list(value: object) -> TypeGuard[list[object]]:
    if not isinstance(value, list):
        return False
    entries: list[object] = value
    return all(isinstance(item, str) for item in entries)
