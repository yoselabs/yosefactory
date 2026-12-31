from __future__ import annotations

import fnmatch
import re
from dataclasses import replace
from typing import TYPE_CHECKING

from yosefactory.feature.model import SIZES

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence

    from yosefactory.feature.model import TaskPlan

__all__ = ["SHARED", "check_plan", "longest_chain", "straight_line_as_one", "with_overlap_needs"]

SHARED = ("uv.lock", "*.lock", "package-lock.json", "pnpm-lock.yaml", "CHANGELOG.md", "catalog/*", "*/__init__.py")
_PAIR = 2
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


def longest_chain(tasks: Sequence[TaskPlan]) -> int:
    needs = {t.key: t.needs for t in tasks}
    depth: dict[str, int] = {}

    def of(key: str) -> int:
        if key not in depth:
            depth[key] = 1 + max((of(n) for n in needs.get(key, ()) if n in needs), default=0)
        return depth[key]

    return max((of(t.key) for t in tasks), default=0)


def straight_line_as_one(tasks: Sequence[TaskPlan]) -> tuple[TaskPlan, ...]:
    if len(tasks) < _PAIR or longest_chain(tasks) != len(tasks):
        return tuple(tasks)
    ordered = sorted(tasks, key=lambda t: len(_reach({x.key: x.needs for x in tasks}, t.key)))
    brief = "\n\n".join(f"Step {n}: {t.brief}" for n, t in enumerate(ordered, 1))
    first = ordered[0]
    return (
        replace(
            first,
            key="T1",
            title=first.title,
            size="m",
            serves=tuple(dict.fromkeys(p for t in ordered for p in t.serves)),
            touches=tuple(dict.fromkeys(f for t in ordered for f in t.touches)),
            needs=(),
            brief=brief,
        ),
    )
