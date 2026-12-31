from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from any_tracker import Item as TrackedItem
from any_tracker import Policy, apply
from any_tracker import plan as any_plan
from process_lock import LockHeldError, ProcessLock

from yosefactory.feature import steps
from yosefactory.feature.derive import Inputs, View, derive
from yosefactory.feature.jsonx import items, strs, text
from yosefactory.feature.model import TaskPlan
from yosefactory.feature.ports import Item
from yosefactory.feature.record import Question
from yosefactory.feature.refs import submission_ref
from yosefactory.feature.steps import size_of
from yosefactory.feature.words import leaks

if TYPE_CHECKING:
    from collections.abc import Generator, Sequence

    from yosefactory.feature.model import Spec
    from yosefactory.feature.ports import Ask, Builder, Event, Integrator, Pager, Prover, Tasks
    from yosefactory.feature.record import Feature, Record

__all__ = ["BusyError", "Report", "World", "advance", "observe", "settle", "split_only"]

BUDGET_WARN = 1.5
_REPORT_TAIL = 1500


@dataclass(frozen=True, slots=True)
class World:
    record: Record
    tasks: Tasks
    builder: Builder
    integrator: Integrator
    prover: Prover
    pager: Pager | None = None
    ask: Ask | None = None
    slots: int = 2


@dataclass(frozen=True, slots=True)
class Report:
    view: View | None
    did: tuple[str, ...]
    warnings: tuple[str, ...] = ()


def observe(world: World) -> Inputs:
    record = world.record
    feature = record.feature_json()
    items = _items(world, feature) if feature.planned else []
    runs = {item.key: list(world.builder.runs(item.key)) for item in items}
    open_tasks = [i.key for i in items if not i.closed]
    status = world.integrator.status(feature.id, open_tasks) if feature.branch else None
    events = list(world.integrator.events(feature.id)) if feature.branch else []
    tip = status.tip if status else ""
    evidence = list(world.prover.current(feature.id)) if tip else []
    paged = world.pager is None or (bool(tip) and world.pager.built(feature.id, tip))
    return Inputs(feature, record.spec(), items, runs, events, status, evidence, record.questions(), paged)


def _published(spec: Spec, plan: TaskPlan) -> Item:
    texts = {p.id: p.text for p in spec.points}
    acceptance = "\n".join(f"{p}: {texts[p]}" for p in plan.serves if p in texts)
    labels = tuple(f"serves:{p}" for p in plan.serves)
    return Item(plan.key, plan.title, acceptance, plan.brief, labels, plan.needs)


def _dump_plan(tasks: Sequence[TaskPlan]) -> str:
    return json.dumps([_plan_row(t) for t in tasks], indent=2, sort_keys=True) + "\n"


def _plan_row(t: TaskPlan) -> dict[str, object]:
    return {
        "key": t.key,
        "title": t.title,
        "size": t.size,
        "serves": list(t.serves),
        "touches": list(t.touches),
        "needs": list(t.needs),
        "brief": t.brief,
    }


def _load_plan(raw: str) -> list[TaskPlan]:
    return [
        TaskPlan(
            text(r, "key"),
            text(r, "title"),
            size_of(text(r, "size")),
            strs(r, "serves"),
            strs(r, "touches"),
            strs(r, "needs"),
            text(r, "brief"),
        )
        for r in items(json.loads(raw))
    ]


def _scoped(feature: str, key: str) -> str:
    return f"{feature}/{key}"


def _wanted(record: Record, feature: Feature, spec: Spec) -> list[Item]:
    tasks = _load_plan(record.plan_text())
    scoped = {t.key: _scoped(feature.id, t.key) for t in tasks}
    return [
        replace(
            _published(spec, t),
            key=scoped[t.key],
            needs=tuple(scoped[n] for n in t.needs),
            parent=feature.id,
            labels=(*_published(spec, t).labels, f"feature:{feature.id}"),
        )
        for t in tasks
    ]


def _items(world: World, feature: Feature) -> list[Item]:
    spec = world.record.spec()
    if spec is None or not world.record.plan_text():
        return []
    closed = {h.key for h in world.tasks.graph.children(feature.id) if h.closed}
    return [replace(i, closed=i.key in closed) for i in _wanted(world.record, feature, spec)]


def _tracked(item: Item, parent: str) -> TrackedItem:
    return TrackedItem(
        item.key,
        item.title,
        item.body,
        item.labels,
        acceptance=item.acceptance or parent,
        parent=item.parent,
        needs=item.needs,
    )


def _file_plan(world: World, feature: Feature, spec: Spec, tasks: Sequence[TaskPlan]) -> list[str]:
    del tasks
    sources = world.record.sources()
    parent = Item(feature.id, spec.title, "", "", (f"feature:{feature.id}", "type:feature"), ())
    wanted = _wanted(world.record, feature, spec)
    for item in (parent, *wanted):
        if leaks(f"{item.title} {item.acceptance} {item.body}", sources):
            return [f"{item.key}: its text repeats the owner's words"]
    label = f"feature:{feature.id}"
    steps_ = any_plan(
        [_tracked(parent, "the feature's points are proven"), *(_tracked(i, i.title) for i in wanted)],
        world.tasks.tracker.list(label),
        Policy(absent="leave"),
    )
    apply(world.tasks.tracker, steps_)
    digest = hashlib.sha256("\n".join(f"{i.key}:{','.join(i.needs)}" for i in wanted).encode()).hexdigest()[:16]
    world.record.write_feature(replace(world.record.feature_json(), planned=digest))
    return []


def split_only(record: Record, ask: Ask, slots: int = 2) -> tuple[list[TaskPlan], list[str], tuple[str, ...]]:
    spec = record.spec()
    if spec is None or record.feature_json().spec_revision == 0:
        return [], ["there is no spec the owner said go to"], ()
    if record.feature_json().planned:
        return _load_plan(record.plan_text()), [], ()
    if not record.plan_text():
        result = steps.split(ask, spec, slots)
        if result.problems:
            return [], list(result.problems), ()
        record.write_plan(_dump_plan(result.tasks))
        return list(result.tasks), [], result.warnings
    return _load_plan(record.plan_text()), [], ()


def _plan(world: World, feature: Feature, spec: Spec) -> tuple[str, ...]:
    record = world.record
    if not record.plan_text():
        if world.ask is None:
            return ("plan:no agent",)
        result = steps.split(world.ask, spec, world.slots)
        if result.problems:
            record.ask(Question("plan", "the split is not valid: " + "; ".join(result.problems), (), "costly"))
            return ("plan:refused",)
        record.write_plan(_dump_plan(result.tasks))
    tasks = _load_plan(record.plan_text())
    problems = _file_plan(world, feature, spec, tasks)
    if problems:
        record.ask(Question("plan-leak", "; ".join(problems), (), "costly"))
        return ("plan:leak",)
    return ("plan:filed",)


def _notes(world: World, task: str, events: Sequence[Event]) -> list[str]:
    runs = world.builder.runs(task)
    notes = [r.report_ref for r in runs if r.report_ref]
    notes += [_report(e.ref) for e in events if e.task == task and e.ref]
    return list(dict.fromkeys(n for n in notes if n))


def _report(ref: str) -> str:
    path = Path(ref)
    return path.read_text(encoding="utf-8", errors="replace")[-_REPORT_TAIL:] if path.is_file() else ""


def _submit_and_close(world: World, view: View, feature: Feature) -> list[str]:
    did: list[str] = []
    for task in view.tasks:
        if task.submit and task.run is not None:
            ref = submission_ref(feature.id, task.key, task.run.n)
            world.integrator.submit(feature.id, task.key, task.run.head, task.run.started_from, ref)
            did.append(f"submit:{task.key}")
    if not view.tip_red and world.integrator.step():
        did.append("round")
    for task in view.tasks:
        if task.close:
            _close(world, feature.id, task.key)
            did.append(f"close:{task.key}")
    return did


def _close(world: World, feature: str, key: str) -> None:
    for held in world.tasks.graph.children(feature):
        if held.key == key and not held.closed:
            world.tasks.tracker.close(held, "merged into the feature branch")


def _start(world: World, view: View, inputs: Inputs) -> list[str]:
    status = inputs.status
    if status is None or status.paused or view.tip_red:
        return []
    items = {i.key: i for i in inputs.items}
    free = world.slots - world.builder.running()
    did: list[str] = []
    for task in view.tasks:
        if free <= 0:
            break
        if task.state == "ready":
            world.builder.start(items[task.key], status.tip, _notes(world, task.key, inputs.events))
            did.append(f"start:{task.key}")
            free -= 1
    return did


def _ask_owner(world: World, view: View) -> list[str]:
    did: list[str] = [
        f"ask:parked-{key}"
        for key in view.stuck
        if world.record.ask(
            Question(f"parked-{key}", f"{key} failed repeatedly; retry, rewrite or defer it", ("retry", "rewrite", "defer"), "costly")
        )
    ]
    if view.tip_red and world.record.ask(Question("tip-red", "the feature branch fails with no suspect", (), "costly")):
        did.append("ask:tip-red")
    return did


def _prove(world: World, view: View, inputs: Inputs, feature: Feature) -> list[str]:
    spec = inputs.spec
    if spec is None or view.state not in {"proving", "ready_for_review"} or not view.complete:
        return []
    did: list[str] = []
    if view.unproven:
        world.prover.capture(feature.id, view.tip, [p for p in spec.points if p.id in view.unproven])
        did.append("prove")
    elif world.pager is not None and not world.pager.built(feature.id, view.tip):
        world.pager.build(feature.id, view.tip)
        did.append("page")
    return did


class BusyError(Exception):
    pass


@contextmanager
def _one_pass(world: World) -> Generator[None]:
    try:
        lock = ProcessLock.acquire_exclusive(world.record.dir / "advance.lock", label="feature advance")
    except LockHeldError as exc:
        message = f"another pass is already advancing {world.record.feature}"
        raise BusyError(message) from exc
    try:
        yield
    finally:
        lock.release()


def _budget(feature: Feature, view: View) -> tuple[str, ...]:
    if feature.estimate_usd > 0 and view.cost_usd > BUDGET_WARN * feature.estimate_usd:
        return (f"budget: {view.cost_usd:.2f} USD spent against an estimate of {feature.estimate_usd:.2f}",)
    return ()


def advance(world: World) -> Report:
    with _one_pass(world):
        return _advance(world)


def _advance(world: World) -> Report:
    record = world.record
    feature = record.feature_json()
    spec = record.spec()
    if feature.abandoned or feature.spec_revision == 0 or spec is None:
        return Report(derive(observe(world)), ())
    did: list[str] = []
    if not feature.planned:
        did += _plan(world, feature, spec)
        feature = record.feature_json()
        if not feature.planned:
            return Report(derive(observe(world)), tuple(did))
    if not feature.branch:
        tip = world.integrator.open_feature(feature.id, feature.base)
        record.write_feature(replace(feature, branch=f"yose/feature/{feature.id}"))
        feature = record.feature_json()
        did.append(f"open:{tip}")
        world.integrator.expose(feature.id)
    world.integrator.expose(feature.id)
    inputs = observe(world)
    view = derive(inputs)
    did += _submit_and_close(world, view, feature)
    world.integrator.expose(feature.id)
    did += _start(world, view, inputs)
    did += _ask_owner(world, view)
    inputs = observe(world)
    view = derive(inputs)
    did += _prove(world, view, inputs, feature)
    view = derive(observe(world)) if did else view
    return Report(view, tuple(did), _budget(feature, view))


def settle(world: World, passes: int = 20) -> Report:
    with _one_pass(world):
        report = _advance(world)
        for _ in range(passes):
            if not report.did:
                break
            report = _advance(world)
        return report
