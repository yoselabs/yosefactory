from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.serve import briefing

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping

    from yosefactory.serve.fold import RunFold

__all__ = ["SETTLED_TASKS", "outcome", "replaced_by", "task_key"]

SETTLED_TASKS = frozenset({"merged", "deferred"})
_DEAD = frozenset({"failed", "stuck", "hold"})


def task_key(fold: RunFold) -> str:
    ids = briefing.split_task(fold.task)[1]
    feature, subtask = ids.get("feature"), ids.get("subtask")
    if isinstance(feature, str) and isinstance(subtask, str):
        return f"{feature}/{subtask}"
    return " ".join(fold.task.split())


def replaced_by(fold: RunFold, runs: Iterable[RunFold], tasks: Mapping[str, str]) -> str:
    if fold.result == "done":
        return ""
    key = task_key(fold)
    if not key:
        return ""
    later = [r for r in runs if r is not fold and task_key(r) == key and (r.started_at or 0.0) > (fold.started_at or 0.0)]
    if later:
        return max(later, key=lambda r: r.started_at or 0.0).run
    return "merged" if tasks.get(key) in SETTLED_TASKS else ""


def outcome(fold: RunFold, state: str, runs: Iterable[RunFold], tasks: Mapping[str, str], saved: Collection[str]) -> str:
    if state not in _DEAD:
        return state
    if replaced_by(fold, runs, tasks):
        return "superseded"
    if state == "failed" and (tasks.get(task_key(fold)) == "parked" or fold.run in saved):
        return "parked"
    return state
