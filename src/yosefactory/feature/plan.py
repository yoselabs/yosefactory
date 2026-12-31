from __future__ import annotations

import fnmatch
import re
from dataclasses import replace
from typing import TYPE_CHECKING

from yosefactory.feature.model import SIZES

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence

    from yosefactory.feature.model import TaskPlan

__all__ = ["MAX_SERVES", "SHARED", "check_plan", "with_overlap_needs"]

MAX_SERVES = 3
SHARED = ("uv.lock", "*.lock", "package-lock.json", "pnpm-lock.yaml", "CHANGELOG.md", "catalog/*", "*/__init__.py")
_KEY = re.compile(r"T[0-9]+")


def _reach(needs: Mapping[str, tuple[str, ...]], start: str) -> set[str]:
    seen: set[str] = set()
    todo = [start]
    while todo:
        for nxt in needs.get(todo.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                todo.append(nxt)
    return seen


def _cycle(tasks: Sequence[TaskPlan]) -> str:
    needs = {t.key: t.needs for t in tasks}
    for task in tasks:
        if task.key in _reach(needs, task.key):
            return task.key
    return ""


def check_plan(point_ids: Collection[str], tasks: Sequence[TaskPlan]) -> list[str]:
    problems: list[str] = []
    keys = [t.key for t in tasks]
    if not tasks:
        return ["the plan has no task"]
    problems += [f"{t.key}: key is not T<number>" for t in tasks if not _KEY.fullmatch(t.key)]
    problems += [f"{key}: used twice" for key in dict.fromkeys(keys) if keys.count(key) > 1]
    for task in tasks:
        problems += [f"{task.key}: serves unknown point {p}" for p in task.serves if p not in point_ids]
        problems += [f"{task.key}: needs unknown task {n}" for n in task.needs if n not in keys]
        if task.size not in SIZES or task.size == "l":
            problems.append(f"{task.key}: size {task.size!r} is above m")
        if not task.serves:
            problems.append(f"{task.key}: serves no acceptance point")
        if not task.brief.strip():
            problems.append(f"{task.key}: has no brief")
    served = {p for t in tasks for p in t.serves}
    problems += [f"{p}: no task serves it" for p in sorted(point_ids) if p not in served]
    loop = _cycle(tasks)
    if loop:
        problems.append(f"{loop}: needs itself through a cycle")
    return problems


def _shared(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def with_overlap_needs(tasks: Sequence[TaskPlan], shared: Iterable[str] = SHARED) -> list[TaskPlan]:
    skip = tuple(shared)
    needs = {t.key: tuple(t.needs) for t in tasks}
    for j, later in enumerate(tasks):
        mine = {p for p in later.touches if not _shared(p, skip)}
        for earlier in tasks[:j]:
            clash = mine & {p for p in earlier.touches if not _shared(p, skip)}
            linked = later.key in _reach(needs, earlier.key) or earlier.key in _reach(needs, later.key)
            if clash and not linked:
                needs[later.key] = (*needs[later.key], earlier.key)
    return [replace(t, needs=needs[t.key]) for t in tasks]
