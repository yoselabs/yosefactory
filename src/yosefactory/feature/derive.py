from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from any_tracker import Held

    from yosefactory.feature.model import Spec, TaskState
    from yosefactory.feature.ports import Event, Evidence, Item, Run, Status
    from yosefactory.feature.record import Feature, Question

__all__ = ["FeatureState", "Inputs", "TaskView", "View", "derive", "serves"]

_SETTLED = ("merged", "deferred")

type FeatureState = Literal["abandoned", "shaping", "planning", "merged", "stuck", "ready_for_review", "proving", "checking", "building"]


@dataclass(frozen=True, slots=True)
class Inputs:
    feature: Feature
    spec: Spec | None
    items: Sequence[Item]
    runs: Mapping[str, Sequence[Run]]
    events: Sequence[Event]
    status: Status | None
    evidence: Sequence[Evidence]
    questions: Sequence[Question]
    paged: bool = True
    held: Mapping[str, Held] = field(default_factory=dict)
    spent_usd: float = 0.0
    cap_usd: float = 0.0


@dataclass(frozen=True, slots=True)
class TaskView:
    key: str
    state: TaskState
    attempts: int
    run: Run | None
    cost_usd: float


@dataclass(frozen=True, slots=True)
class View:
    state: FeatureState
    tasks: tuple[TaskView, ...]
    tip: str
    tree: str
    complete: bool
    stuck: tuple[str, ...]
    needs_you: tuple[str, ...]
    cost_usd: float
    tip_red: bool
    unproven: tuple[str, ...]


def serves(item: Item) -> tuple[str, ...]:
    return tuple(label.removeprefix("serves:") for label in item.labels if label.startswith("serves:"))


def _task(item: Item, inputs: Inputs) -> TaskView:
    runs = inputs.runs.get(item.key, ())
    held = inputs.held.get(item.key)
    state: TaskState
    if "deferred" in item.labels:
        state = "deferred"
    elif held is None or held.blocked_by:
        state = "waiting"
    elif held.closed:
        state = "merged"
    elif held.parked:
        state = "parked"
    elif runs and runs[-1].state == "built" and not _reverted(inputs.events, item.key):
        state = "built"
    elif held.status == "in_progress" and not held.lapsed:
        state = "running"
    else:
        state = "ready"
    failed = sum(1 for r in runs if r.state == "failed")
    return TaskView(item.key, state, failed, runs[-1] if runs else None, sum(r.cost_usd for r in runs))


def _reverted(events: Sequence[Event], key: str) -> bool:
    last = [e.kind for e in events if e.task == key][-1:]
    return last == ["reverted"]


def _tasks(inputs: Inputs) -> tuple[TaskView, ...]:
    return tuple(_task(item, inputs) for item in sorted(inputs.items, key=lambda i: i.key))


_TIP_EVENTS = {"tip_red", "merged", "reverted", "synced", "complete", "culprit", "full_red"}


_UNREVERTED = frozenset({"revert_failed", "revert_refused"})


def total_usd(inputs: Inputs, tasks: Sequence[TaskView]) -> float:
    return inputs.spent_usd + sum(t.cost_usd for t in tasks)


def _cap_line(inputs: Inputs, tasks: Sequence[TaskView]) -> tuple[str, ...]:
    return (f"cost_cap:{total_usd(inputs, tasks):.2f}/{inputs.cap_usd:.2f}",) if capped(inputs, tasks) else ()


def capped(inputs: Inputs, tasks: Sequence[TaskView]) -> bool:
    return inputs.cap_usd > 0 and total_usd(inputs, tasks) >= inputs.cap_usd


def revert_failed(events: Sequence[Event]) -> tuple[str, ...]:
    last = {e.task: e.kind for e in events if e.task}
    return tuple(task for task, kind in last.items() if kind in _UNREVERTED)


def _tip_red(events: Sequence[Event]) -> bool:
    last = [e.kind for e in events if e.kind in _TIP_EVENTS][-1:]
    return last == ["tip_red"]


def _unproven(inputs: Inputs) -> tuple[str, ...]:
    if inputs.spec is None:
        return ()
    have = {e.point for e in inputs.evidence if e.status in {"proven", "waived", "needs_look"}}
    return tuple(p.id for p in inputs.spec.points if p.id not in have)


def _state(inputs: Inputs, tasks: Sequence[TaskView], *, complete: bool, unproven: Sequence[str]) -> FeatureState:
    feature = inputs.feature
    all_done = bool(tasks) and all(t.state in _SETTLED for t in tasks)
    order: list[tuple[bool, FeatureState]] = [
        (feature.abandoned, "abandoned"),
        (feature.spec_revision == 0, "shaping"),
        (not feature.planned, "planning"),
        (feature.merged, "merged"),
        (bool(revert_failed(inputs.events)) or capped(inputs, tasks), "stuck"),
        (all_done and complete and not unproven and inputs.paged, "ready_for_review"),
        (all_done and complete, "proving"),
        (all_done, "checking"),
    ]
    return next((name for hit, name in order if hit), "building")


def derive(inputs: Inputs) -> View:
    tasks = _tasks(inputs)
    complete = inputs.status.complete if inputs.status else False
    tree = inputs.status.tree if inputs.status else ""
    unproven = _unproven(inputs)
    state = _state(inputs, tasks, complete=complete, unproven=unproven)
    unrevertable = revert_failed(inputs.events)
    stuck = (*(t.key for t in tasks if t.state == "parked"), *unrevertable)
    tip_red = _tip_red(inputs.events)
    open_questions = tuple(f"question:{q.id}" for q in inputs.questions if not q.answer)
    bad = tuple(f"evidence:{e.point}" for e in inputs.evidence if e.status in {"failed", "needs_look"})
    return View(
        state,
        tasks,
        inputs.status.tip if inputs.status else "",
        tree,
        complete,
        stuck,
        (
            *_cap_line(inputs, tasks),
            *(f"parked:{k}" for k in stuck if k not in unrevertable),
            *(f"revert_failed:{k}" for k in unrevertable),
            *open_questions,
            *bad,
        ),
        sum(t.cost_usd for t in tasks),
        tip_red,
        unproven,
    )
