"""Lessons: the few standing changes the owner accepted, and whether each still earns its place.

The lessons file is tracked in the repo and only an owner's command writes it. What a lesson is doing now (on trial, kept,
dropped, retired) is not stored: it is worked out from the run history every time, under terms the owner accepted with the
lesson. So a lesson that does not prove itself stops being applied without anyone editing anything, and nothing here can
turn a lesson on.

A rule is tested by holding it back from part of the tasks it could apply to and comparing the two groups, never by
comparing before with after: runs often get better or worse for reasons that have nothing to do with the rule.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from math import comb
from typing import TYPE_CHECKING

from yosefactory.history import DAY

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from yosefactory.history import Record

__all__ = ["Arm", "Lesson", "Status", "Terms", "fisher_less", "for_task", "load", "save", "status"]

MAX_RULES = 5
TRIAL_HOLDOUT = 0.5
HARM_ALPHA = 0.05


@dataclass(frozen=True, slots=True)
class Terms:
    """What the owner agreed to when accepting a rule. ``trial_tasks``: tasks looked at once, then the rule is kept or dropped.
    ``trial_days``: a trial that has not seen that many tasks by then is dropped. ``review_tasks``: size of each later check;
    ``review_days``: a check that has waited this long is made on the tasks it has.
    ``holdout``: share of tasks a kept rule is still held back from, so there is always something to compare with."""

    trial_tasks: int = 30
    trial_days: float = 45.0
    review_tasks: int = 60
    review_days: float = 90.0
    holdout: float = 0.2
    alpha: float = 0.1


@dataclass(frozen=True, slots=True)
class Lesson:
    """``kind``: rule (text added to the workflow's agent prompts), ticket (a fix tracked elsewhere) or declined (the owner
    said no). ``signature`` is the ``node/cause`` it answers. ``fixed_at`` is when a ticket's fix landed."""

    id: str
    kind: str
    workflow: str
    signature: str
    text: str
    accepted_at: float
    accepted_by: str
    fixed_at: float | None = None
    terms: Terms = field(default_factory=Terms)


@dataclass(frozen=True, slots=True)
class Arm:
    """One group of tasks: how many, how many hit the lesson's cause, how many ended failed, and how many did either
    (``bad``). Groups are compared on ``bad``: a rule that stops tasks before they reach the check has not helped."""

    tasks: int = 0
    hit: int = 0
    failed: int = 0
    bad: int = 0

    @property
    def rate(self) -> float:
        return self.bad / self.tasks if self.tasks else 0.0

    def __str__(self) -> str:
        return f"{self.bad} of {self.tasks}"


@dataclass(frozen=True, slots=True)
class Status:
    """``state``: trial | kept | dropped | retired for a rule; open | fixed for a ticket; declined. ``applies`` says whether
    runs get the rule; ``holdout`` is the share held back while it applies. ``ended_at`` is when it stopped applying."""

    state: str
    reason: str
    applies: bool = False
    holdout: float = 0.0
    with_rule: Arm = field(default_factory=Arm)
    without_rule: Arm = field(default_factory=Arm)
    ended_at: float | None = None


@dataclass(frozen=True, slots=True)
class _Task:
    at: float
    treated: bool
    hit: bool
    failed: bool


def fisher_less(hit_a: int, n_a: int, hit_b: int, n_b: int) -> float:
    """Fisher's exact test, one side: how likely group a would hit this rarely by luck if both groups hit equally often."""
    k, total = hit_a + hit_b, n_a + n_b
    if not n_a or not n_b:
        return 1.0
    ways = sum(comb(n_a, x) * comb(n_b, k - x) for x in range(max(0, k - n_b), hit_a + 1))
    return ways / comb(total, k)


def status(lesson: Lesson, history: Sequence[Record], now: float) -> Status:
    """What the lesson is doing at ``now``, from the history alone."""
    if lesson.kind == "declined":
        return Status("declined", "the owner said no")
    if lesson.kind == "ticket":
        return Status("fixed", "fix landed; the cause is watched again from then") if lesson.fixed_at else Status("open", "fix not landed")
    return _rule_status(lesson, history, now)


def _rule_status(lesson: Lesson, history: Sequence[Record], now: float) -> Status:
    terms = lesson.terms
    deadline = lesson.accepted_at + terms.trial_days * DAY
    tasks = _tasks(lesson, history)
    trial = [t for t in tasks[: terms.trial_tasks] if t.at <= deadline]
    with_rule, without = _arm(trial, treated=True), _arm(trial, treated=False)
    for n in range(1, len(trial) + 1):  # an end is final: tasks that come later cannot undo it
        a, b = _arm(trial[:n], treated=True), _arm(trial[:n], treated=False)
        if fisher_less(b.failed, b.tasks, a.failed, a.tasks) <= HARM_ALPHA:
            reason = f"harm: {a.failed} of {a.tasks} tasks failed with the rule, {b.failed} of {b.tasks} without"
            return Status("dropped", reason, with_rule=a, without_rule=b, ended_at=trial[n - 1].at)
    if len(trial) < terms.trial_tasks:
        if now > deadline or len(tasks) > len(trial):
            reason = f"unproven: only {len(trial)} of {terms.trial_tasks} tasks in {terms.trial_days:g} days"
            return Status("dropped", reason, with_rule=with_rule, without_rule=without, ended_at=deadline)
        reason = f"{len(trial)} of {terms.trial_tasks} tasks seen"
        return Status("trial", reason, applies=True, holdout=TRIAL_HOLDOUT, with_rule=with_rule, without_rule=without)
    p = fisher_less(with_rule.bad, with_rule.tasks, without.bad, without.tasks)
    numbers = f"{with_rule} hit the cause or failed with the rule, {without} without (p={p:.2f})"
    if not (with_rule.rate < without.rate and p <= terms.alpha):
        return Status("dropped", f"unproven: {numbers}", with_rule=with_rule, without_rule=without, ended_at=trial[-1].at)
    return _review(lesson, tasks[terms.trial_tasks :], trial[-1].at, now, numbers) or Status(
        "kept", f"helped in trial: {numbers}", applies=True, holdout=terms.holdout, with_rule=with_rule, without_rule=without
    )


def _review(lesson: Lesson, later: Sequence[_Task], kept_at: float, now: float, trial_numbers: str) -> Status | None:
    """The first review in which a kept rule no longer earns its place, if any. The rule has to keep winning: a review
    is made on every ``review_tasks`` tasks, and on fewer when ``review_days`` have passed since the last one."""
    size, days, start, opened = lesson.terms.review_tasks, lesson.terms.review_days * DAY, 0, kept_at
    while True:
        close = opened + days
        window = [t for t in later[start : start + size] if t.at <= close]
        full = len(window) == size
        if not full and now <= close:
            return None
        if not window:
            return Status("retired", f"unused: no task in {lesson.terms.review_days:g} days (trial: {trial_numbers})", ended_at=close)
        with_rule, without = _arm(window, treated=True), _arm(window, treated=False)
        numbers = f"{with_rule} hit the cause or failed with the rule, {without} without"
        reason = ""
        if without.hit == 0:
            reason = f"cause gone: nothing held back hit it ({numbers})"
        elif with_rule.rate >= without.rate:
            reason = f"no longer helps: {numbers}"
        closed_at = window[-1].at if full else close
        if reason:
            return Status("retired", f"{reason} (trial: {trial_numbers})", with_rule=with_rule, without_rule=without, ended_at=closed_at)
        start, opened = start + len(window), closed_at


def _tasks(lesson: Lesson, history: Sequence[Record]) -> list[_Task]:
    """The tasks this lesson was applied to or held back from, oldest first. A task counts once, however often it ran;
    one that was given the rule in some runs and not in others tells nothing and is left out."""
    by_task: dict[str, list[Record]] = {}
    for r in history:
        if r.workflow == lesson.workflow and r.at >= lesson.accepted_at and (lesson.id in r.applied or lesson.id in r.held):
            by_task.setdefault(r.task, []).append(r)
    tasks: list[_Task] = []
    for runs in by_task.values():
        arms = {lesson.id in r.applied for r in runs}
        if len(arms) != 1:
            continue
        last = max(runs, key=lambda r: r.at)
        hit = any(lesson.signature in r.hits for r in runs)
        tasks.append(_Task(min(r.at for r in runs), arms.pop(), hit, last.failed))
    return sorted(tasks, key=lambda t: t.at)


def _arm(tasks: Sequence[_Task], *, treated: bool) -> Arm:
    mine = [t for t in tasks if t.treated == treated]
    return Arm(len(mine), sum(t.hit for t in mine), sum(t.failed for t in mine), sum(t.hit or t.failed for t in mine))


def for_task(lessons: Sequence[Lesson], history: Sequence[Record], workflow: str, task: str, now: float) -> tuple[list[Lesson], list[str]]:
    """The rules a run of ``task`` gets, and the ids of the rules it is deliberately not given.

    Which group a task falls in depends only on the lesson and the task, so every run of one task is treated alike.
    Never more than ``MAX_RULES`` rules, oldest first, whatever the file holds.
    """
    applied: list[Lesson] = []
    held: list[str] = []
    for lesson in sorted(lessons, key=lambda x: x.accepted_at):
        if lesson.kind != "rule" or lesson.workflow != workflow or len(applied) + len(held) >= MAX_RULES:
            continue
        now_status = status(lesson, history, now)
        if not now_status.applies:
            continue
        draw = int(hashlib.sha256(f"{lesson.id}:{task}".encode()).hexdigest()[:8], 16) / 2**32
        if draw < now_status.holdout:
            held.append(lesson.id)
        else:
            applied.append(lesson)
    return applied, held


def load(path: Path) -> list[Lesson]:
    """The lessons file. A file that cannot be read as lessons is an error, never an empty list: a run must not go on
    as if the owner had accepted nothing."""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        found = [_lesson({str(k): v for k, v in item.items()}) for item in raw["lessons"]]
    except (ValueError, KeyError, TypeError) as exc:
        message = f"{path}: not a lessons file ({type(exc).__name__}: {exc})"
        raise ValueError(message) from exc
    return found


def _lesson(item: dict[str, object]) -> Lesson:
    given = item.get("terms")
    t: dict[str, object] = {str(k): v for k, v in given.items()} if isinstance(given, dict) else {}
    d = Terms()
    terms = Terms(
        int(_number(t, "trial_tasks", d.trial_tasks)),
        _number(t, "trial_days", d.trial_days),
        int(_number(t, "review_tasks", d.review_tasks)),
        _number(t, "review_days", d.review_days),
        _number(t, "holdout", d.holdout),
        _number(t, "alpha", d.alpha),
    )
    fixed = None if item.get("fixed_at") is None else _number(item, "fixed_at", 0)
    ident, kind, workflow, signature, text, by = (str(item[key]) for key in ("id", "kind", "workflow", "signature", "text", "accepted_by"))
    lesson = Lesson(ident, kind, workflow, signature, text, _number(item, "accepted_at", 0), by, fixed, terms)
    if terms.trial_tasks < 1 or terms.review_tasks < 1 or not 0 < terms.holdout < 1 or lesson.kind not in {"rule", "ticket", "declined"}:
        message = f"lesson {lesson.id}: bad kind or terms"
        raise ValueError(message)
    return lesson


def _number(source: dict[str, object], key: str, default: float) -> float:
    value = source.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        message = f"{key} must be a number above zero"
        raise TypeError(message)
    return float(value)


def save(path: Path, lessons: Sequence[Lesson]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"version": 1, "lessons": [asdict(x) for x in lessons]}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
