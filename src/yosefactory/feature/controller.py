from __future__ import annotations

import hashlib
import json
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from any_land import SourceUnreadableError
from any_tracker import Claim, Policy, apply
from any_tracker import Item as TrackedItem
from any_tracker import plan as any_plan
from process_lock import LockHeldError, ProcessLock

from yosefactory.feature import binding, receipts
from yosefactory.feature.cap import spent
from yosefactory.feature.derive import Inputs, View, derive, revert_failed
from yosefactory.feature.jsonx import items, number, strs, text
from yosefactory.feature.model import TaskPlan
from yosefactory.feature.ports import Item
from yosefactory.feature.publish import PublishFailedError, PublishRefusedError, private_words
from yosefactory.feature.record import Question
from yosefactory.feature.reviewing import apply_intents, is_review, owner_overrides, placeholder
from yosefactory.feature.shaping import steps
from yosefactory.feature.shaping.steps import size_of
from yosefactory.feature.shaping.words import leaks

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping, Sequence

    from any_ticket_loop import Loop
    from any_tracker import Held

    from yosefactory.feature.model import Spec
    from yosefactory.feature.ports import Ask, Builder, Integrator, Pager, Prover, Tasks
    from yosefactory.feature.publish import Publishes
    from yosefactory.feature.record import Feature, Record
    from yosefactory.feature.reviewer import Reviews

__all__ = [
    "DEFAULT_FEATURE_CAP_USD",
    "BusyError",
    "Report",
    "World",
    "advance",
    "observe",
    "published_item",
    "settle",
    "split_only",
    "wanted_items",
]

BUDGET_WARN = 1.5


DEFAULT_FEATURE_CAP_USD = 40.0


@dataclass(frozen=True, slots=True)
class World:
    record: Record
    tasks: Tasks
    loop: Loop
    builder: Builder
    integrator: Integrator
    prover: Prover
    pager: Pager | None = None
    ask: Ask | None = None
    slots: int = 2
    feature_cap_usd: float = DEFAULT_FEATURE_CAP_USD
    publisher: Publishes | None = None
    reviewer: Reviews | None = None


@dataclass(frozen=True, slots=True)
class Report:
    view: View | None
    did: tuple[str, ...]
    warnings: tuple[str, ...] = ()
    took: str = ""


def observe(world: World) -> Inputs:
    record = world.record
    feature = record.feature_json()
    held = {h.key: h for h in world.tasks.graph.children(feature.id)} if feature.planned else {}
    items = _items(world, feature, held) if feature.planned else []
    runs = {item.key: list(world.builder.runs(item.key)) for item in items}
    open_tasks = [i.key for i in items if not i.closed]
    status = world.integrator.status(feature.id, open_tasks) if feature.branch else None
    events = list(world.integrator.events(feature.id)) if feature.branch else []
    tip = status.tip if status else ""
    spec = record.spec()
    evidence = owner_overrides(world.prover.current(feature.id, tip, spec.points), record, tip) if tip and spec else []
    paged = world.pager is None or (bool(tip) and world.pager.built(feature.id, tip))
    return Inputs(
        feature, record.spec(), items, runs, events, status, evidence, record.questions(), paged, held, spent(record), world.feature_cap_usd
    )


_NAME_TESTS = (
    "\n\nProof: for each acceptance point above that is proven by tests, write the file(s) {files} as "
    '{{"tests": ["path/to/test_file.py::test_name"]}}: the exact ids of tests that you wrote or that exist, '
    "inside this repository, with no options. The tests must run and pass (skipped ones do not count). "
    "Never change the acceptance text or name a command. The subtask is sent back if a point names no passing test."
)


def published_item(spec: Spec, plan: TaskPlan) -> Item:
    texts = {p.id: p.text for p in spec.points}
    acceptance = "\n".join(f"{p}: {texts[p]}" for p in plan.serves if p in texts)
    named = [p.id for p in spec.points if p.id in plan.serves and p.proof == "test"]
    brief = plan.brief + _NAME_TESTS.format(files=" ".join(f"{binding.PROOF_DIR}/{i}.json" for i in named)) if named else plan.brief
    labels = tuple(f"serves:{p}" for p in plan.serves)
    return Item(plan.key, plan.title, acceptance, brief, labels, plan.needs)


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


def wanted_items(record: Record) -> list[Item]:
    spec = record.spec()
    return _wanted(record, record.feature_json(), spec, publish=False) if spec is not None and record.plan_text() else []


def _wanted(record: Record, feature: Feature, spec: Spec, *, publish: bool = True) -> list[Item]:
    tasks = _load_plan(record.plan_text())
    scoped = {t.key: _scoped(feature.id, t.key) for t in tasks}
    return [
        replace(
            published_item(spec, t),
            title=f"Review comment {t.key}" if publish and is_review(t.key) else t.title,
            body=placeholder(t.key) if publish and is_review(t.key) else t.brief,
            key=scoped[t.key],
            needs=tuple(scoped[n] for n in t.needs),
            parent=feature.id,
            labels=(*published_item(spec, t).labels, f"feature:{feature.id}", f"subtask:{feature.id}"),
        )
        for t in tasks
    ]


def _items(world: World, feature: Feature, held: Mapping[str, Held]) -> list[Item]:
    spec = world.record.spec()
    if spec is None or not world.record.plan_text():
        return []
    return [replace(i, closed=i.key in held and held[i.key].closed) for i in _wanted(world.record, feature, spec)]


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


def _digest(wanted: Sequence[Item]) -> str:
    return hashlib.sha256("\n".join(f"{i.key}:{','.join(i.needs)}" for i in wanted).encode()).hexdigest()[:16]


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
    world.record.write_feature(replace(world.record.feature_json(), planned=_digest(wanted)))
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


def _dependents(items: Sequence[Item], key: str) -> list[str]:
    found: list[str] = [i.key for i in items if key in i.needs]
    for name in list(found):
        found += [d for d in _dependents(items, name) if d not in found]
    return found


def _reopen(world: World, held: Held) -> None:
    opened = world.tasks.tracker.reopen(held)
    if opened.holder:
        world.tasks.dispatch.release(Claim(opened.id, opened.holder))


def _repair(world: World, inputs: Inputs, feature: Feature) -> list[str]:
    did: list[str] = []
    suspects = inputs.status.suspects if inputs.status else ()
    unrevertable = revert_failed(inputs.events)
    for key in suspects:
        if key in unrevertable:
            continue
        world.integrator.revert(feature.id, key, _dependents(inputs.items, key))
        held = inputs.held.get(key)
        if held is not None and held.closed:
            _reopen(world, held)
        did.append(f"revert:{key}")
    last = {e.task: e.kind for e in inputs.events if e.task}
    for key, kind in last.items():
        held = inputs.held.get(key)
        if kind == "reverted" and held is not None and held.closed:
            _reopen(world, held)
            did.append(f"reopen:{key}")
    return did


def _run_tasks(world: World, view: View, inputs: Inputs) -> list[str]:
    if not view.tip_red and world.integrator.step():
        return ["round"]
    status = inputs.status
    if status is None or status.paused or view.tip_red or any(line.startswith("cost_cap:") for line in view.needs_you):
        return []
    report = world.loop.tick()
    for error in report.errors:
        sys.stderr.write(f"feature loop: {error}\n")
    return [
        *(f"start:{k}" for k in report.started),
        *(f"close:{k}" for k in report.closed),
        *(f"park:{k}" for k in report.parked),
        *(f"lost:{k}" for k in report.lost),
    ]


def _ask_owner(world: World, view: View) -> list[str]:
    did: list[str] = [
        f"ask:parked-{key}"
        for key in view.stuck
        if f"parked:{key}" in view.needs_you
        and world.record.ask(
            Question(f"parked-{key}", f"{key} failed repeatedly; retry, rewrite or defer it", ("retry", "rewrite", "defer"), "costly")
        )
    ]
    for line in view.needs_you:
        if line.startswith("cost_cap:") and world.record.ask(
            Question("cost-cap", f"spent {line.removeprefix('cost_cap:')} USD; nothing new starts until you raise the limit", (), "costly")
        ):
            did.append("ask:cost-cap")
        key = line.removeprefix("revert_failed:")
        if key != line and world.record.ask(
            Question(
                f"revert-failed-{key}",
                f"{key} broke the full check but later merges touch the same lines, so it cannot be reverted; fix by hand or send back",
                (),
                "costly",
            )
        ):
            did.append(f"ask:revert-failed-{key}")
    if view.tip_red and world.record.ask(Question("tip-red", "the feature branch fails with no suspect", (), "costly")):
        did.append("ask:tip-red")
    return did


def _prove(world: World, view: View, inputs: Inputs, feature: Feature) -> list[str]:
    spec = inputs.spec
    if spec is None or view.state not in {"proving", "ready_for_review"} or not view.complete:
        return []
    did: list[str] = []
    if view.unproven:
        world.prover.capture(feature.id, view.tip, spec.points)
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
        return _guarded(world)


def status_tip(world: World, feature: Feature) -> str:
    status = world.integrator.status(feature.id, ())
    return status.tip if status else ""


def _guarded(world: World) -> Report:
    try:
        return _advance(world)
    except SourceUnreadableError as exc:
        world.record.ask(Question("source-unreadable", str(exc), (), "costly"))
        return Report(None, (), (f"stopped: {exc}",))


class _Marks:
    def __init__(self) -> None:
        self._last = time.monotonic()
        self._rows: list[str] = []

    def at(self, name: str) -> None:
        now = time.monotonic()
        self._rows.append(f"{name} {now - self._last:.1f}s")
        self._last = now

    def text(self) -> str:
        return ", ".join(self._rows)


def _advance(world: World) -> Report:
    marks = _Marks()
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
    marks.at("open")
    taken, refile = apply_intents(record, status_tip(world, feature), derive(observe(world)).state)
    did += taken
    did += _publish(world)
    if refile or (record.plan_text() and _digest(wanted_items(record)) != feature.planned):
        record.write_feature(replace(feature, planned=""))
        did += _plan(world, record.feature_json(), spec)
        feature = record.feature_json()
    marks.at("intents")
    inputs = observe(world)
    view = derive(inputs)
    marks.at("observe")
    did += _repair(world, inputs, feature)
    marks.at("repair")
    did += _run_tasks(world, view, inputs)
    marks.at("tasks")
    world.integrator.expose(feature.id)
    did += _ask_owner(world, view)
    inputs = observe(world)
    view = derive(inputs)
    marks.at("owner")
    did += _prove(world, view, inputs, feature)
    marks.at("prove")
    view = derive(observe(world)) if did else view
    did += _review(world, view, feature)
    return Report(view, tuple(did), _budget(feature, view), marks.text())


_PUBLISH_TRIES = 3


def _review(world: World, view: View, feature: Feature) -> list[str]:
    if world.reviewer is None or view.state != "ready_for_review" or not view.tip:
        return []
    return [f"review:{view.tip[:12]}"] if world.reviewer.start(world.record, feature, world.record.spec(), view.tip) else []


def _publish(world: World) -> list[str]:
    record, publisher = world.record, world.publisher
    feature = record.feature_json()
    done = receipts.published(record)
    settled = text(done, "tip") == feature.approved_tip and bool(done.get("url") or done.get("refused"))
    if publisher is None or not feature.approved_tip or settled:
        return []
    accepted = receipts.accepted(record)
    unshown = strs(accepted, "unshown") if text(accepted, "tip") == feature.approved_tip else ()
    tries = int(number(done, "tries")) if text(done, "tip") == feature.approved_tip else 0
    if tries >= _PUBLISH_TRIES:
        return []
    try:
        out = publisher.publish(feature, record.spec(), unshown, private_words(record))
    except PublishRefusedError as exc:
        receipts.mark_published(record, {"tip": feature.approved_tip, "refused": str(exc)})
        return [f"publish-refused:{feature.approved_tip[:12]}"]
    except PublishFailedError as exc:
        receipts.mark_published(record, {"tip": feature.approved_tip, "tries": tries + 1, "error": str(exc)})
        return [f"publish-failed:{feature.approved_tip[:12]}"]
    receipts.mark_published(record, {"tip": out.tip, "branch": out.branch, "url": out.url})
    return [f"publish:{out.url}"]


def settle(world: World, passes: int = 20) -> Report:
    with _one_pass(world):
        report = _guarded(world)
        for _ in range(passes):
            if not report.did:
                break
            report = _guarded(world)
        return report
