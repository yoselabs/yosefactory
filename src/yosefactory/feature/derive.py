from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from yosefactory.feature.model import Spec, TaskState
    from yosefactory.feature.ports import Event, Evidence, Item, Run, Status
    from yosefactory.feature.record import Feature, Question

__all__ = ["MAX_ATTEMPTS", "FeatureState", "Inputs", "TaskView", "View", "derive", "serves"]

MAX_ATTEMPTS = 3
_VERDICTS = ("merged", "conflict", "red", "held", "culprit")
_SETTLED = ("merged", "deferred")

type FeatureState = Literal["abandoned", "shaping", "planning", "merged", "ready_for_review", "proving", "checking", "building"]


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


@dataclass(frozen=True, slots=True)
class TaskView:
    key: str
    state: TaskState
    attempts: int
    run: Run | None
    verdict: str
    submit: bool
    close: bool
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


def _verdict(events: Sequence[Event], task: str, run: Run | None) -> str:
    if run is None or run.state != "built":
        return ""
    last = ""
    for event in events:
        if event.task != task:
            continue
        if event.kind in _VERDICTS and event.head == run.head:
            last = event.kind
        elif event.kind == "reverted" and last == "merged":
            last = "reverted"
    return last


def _attempts(runs: Sequence[Run], events: Sequence[Event], task: str) -> int:
    heads_bad = {e.head for e in events if e.task == task and e.kind in {"conflict", "red", "held", "culprit"}}
    reverted = sum(1 for e in events if e.task == task and e.kind == "reverted")
    failed = sum(1 for r in runs if r.state == "failed" or (r.state == "built" and r.head in heads_bad))
    return failed + reverted


def _task(item: Item, inputs: Inputs, settled: set[str]) -> TaskView:
    runs = inputs.runs.get(item.key, ())
    run = runs[-1] if runs else None
    verdict = _verdict(inputs.events, item.key, run)
    attempts = _attempts(runs, inputs.events, item.key)
    cost = sum(r.cost_usd for r in runs)
    submit = run is not None and run.state == "built" and verdict == ""
    state: TaskState
    if "deferred" in item.labels:
        state = "deferred"
    elif (item.closed and verdict != "reverted") or verdict == "merged":
        state = "merged"
    elif run is not None and (run.state == "running" or submit):
        state = "running"
    elif attempts >= MAX_ATTEMPTS:
        state = "parked"
    elif all(n in settled for n in item.needs):
        state = "ready"
    else:
        state = "waiting"
    return TaskView(item.key, state, attempts, run, verdict, submit, verdict == "merged" and not item.closed, cost)


def _tasks(inputs: Inputs) -> tuple[TaskView, ...]:
    settled = {i.key for i in inputs.items if i.closed or "deferred" in i.labels}
    settled |= {e.task for e in inputs.events if e.kind == "merged"}
    for event in inputs.events:
        if event.kind == "reverted":
            settled.discard(event.task)
        elif event.kind == "merged":
            settled.add(event.task)
    return tuple(_task(item, inputs, settled) for item in sorted(inputs.items, key=lambda i: i.key))


def _complete(events: Sequence[Event]) -> tuple[bool, str]:
    done, tree = False, ""
    for event in events:
        if event.kind == "complete":
            done, tree = True, event.tree
        elif event.kind in {"merged", "reverted", "synced", "full_red", "tip_red", "culprit"}:
            done = False
    return done, tree


_TIP_EVENTS = {"tip_red", "merged", "reverted", "synced", "complete", "culprit", "full_red"}


def _tip_red(events: Sequence[Event]) -> bool:
    last = [e.kind for e in events if e.kind in _TIP_EVENTS][-1:]
    return last == ["tip_red"]


def _unproven(inputs: Inputs, tree: str) -> tuple[str, ...]:
    if inputs.spec is None:
        return ()
    have = {e.point for e in inputs.evidence if e.tree == tree and e.status != "stale"}
    return tuple(p.id for p in inputs.spec.points if p.id not in have)


def _state(inputs: Inputs, tasks: Sequence[TaskView], *, complete: bool, unproven: Sequence[str]) -> FeatureState:
    feature = inputs.feature
    all_done = bool(tasks) and all(t.state in _SETTLED for t in tasks)
    order: list[tuple[bool, FeatureState]] = [
        (feature.abandoned, "abandoned"),
        (feature.spec_revision == 0, "shaping"),
        (not feature.planned, "planning"),
        (feature.merged, "merged"),
        (all_done and complete and not unproven and inputs.paged, "ready_for_review"),
        (all_done and complete, "proving"),
        (all_done, "checking"),
    ]
    return next((name for hit, name in order if hit), "building")


def derive(inputs: Inputs) -> View:
    tasks = _tasks(inputs)
    complete, tree = _complete(inputs.events)
    unproven = _unproven(inputs, tree)
    state = _state(inputs, tasks, complete=complete, unproven=unproven)
    stuck = tuple(t.key for t in tasks if t.state == "parked")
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
        (*(f"parked:{k}" for k in stuck), *open_questions, *bad),
        sum(t.cost_usd for t in tasks),
        tip_red,
        unproven,
    )
