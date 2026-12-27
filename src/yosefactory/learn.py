"""The learning loop: count repeated causes in the run history, propose at most a few changes, and leave the deciding to the owner.

One pass reads the history and the lessons file and returns a report. It writes nothing: proposals are worked out again on every
pass, so there is no queue of notes to grow. The only things that persist are the history (one line per run, read by no model) and
the lessons file, which only the owner's ``accept``, ``decline`` and ``fixed`` commands write and which holds a capped number of rules.

What a repeated cause becomes is decided by kind, not by a model: a gate step that keeps failing across several days becomes a
rule proposal (testable, see ``lessons``); an agent run or a tool that keeps failing, or a burst on a single day, becomes a ticket
proposal, because telling agents to be careful does not fix a broken environment.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING

from yosefactory import history as runs
from yosefactory import lessons as book
from yosefactory.history import DAY, Record
from yosefactory.lessons import Lesson

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from any_workflow import Node

    from yosefactory.runner import Context, Executor, Outcome

__all__ = ["LESSONS", "LearnError", "Proposal", "Session", "accept", "decline", "fixed", "propose", "prune", "report"]

LESSONS = "workflows/lessons.json"
HISTORY = ".yose/history.jsonl"
WINDOW_DAYS = 30.0
MIN_TASKS = 3
MIN_RATE = 0.15
MAX_PROPOSALS = 3
MAX_TEXT_CHARS = 400
TOMBSTONE_DAYS = 90.0
_SIGNATURE = re.compile(r"[\w.-]{1,60}/[a-z]+:[a-z0-9._-]{1,40}")
_RULES_HEAD = "## Standing rules for this repo"


class LearnError(Exception):
    """An owner's command could not be carried out; nothing was written."""


@dataclass(frozen=True, slots=True)
class Proposal:
    """A change the owner may accept. ``id`` names the change itself (kind, workflow, cause, text), not the counts behind it,
    so an acceptance is tied to exactly the text that was shown. ``blocked`` says why it cannot be accepted as it stands."""

    id: str
    kind: str
    workflow: str
    signature: str
    text: str
    why: str
    tasks_hit: int
    tasks_seen: int
    runs: tuple[str, ...]
    blocked: str = ""


def propose(history: Sequence[Record], lessons: Sequence[Lesson], now: float) -> tuple[list[Proposal], int]:
    """The strongest few repeated causes nothing answers yet, and how many more were left below the cap."""
    recent = [r for r in history if now - WINDOW_DAYS * DAY <= r.at <= now]
    found: list[Proposal] = []
    for workflow in sorted({r.workflow for r in recent}):
        mine = [r for r in recent if r.workflow == workflow]
        rules = sum(1 for x in lessons if x.kind == "rule" and x.workflow == workflow and book.status(x, history, now).applies)
        for signature in sorted({hit for r in mine for hit in r.hits if _SIGNATURE.fullmatch(hit)}):
            since = _since(lessons, history, workflow, signature, now)
            if since is None:
                continue
            proposal = _proposal(workflow, signature, [r for r in mine if r.at > since])
            if proposal is not None:
                full = proposal.kind == "rule" and rules >= book.MAX_RULES
                found.append(
                    replace(proposal, blocked=f"no room: {rules} rules already apply to {workflow}; one must end first")
                    if full
                    else proposal
                )
    found.sort(key=lambda p: (-p.tasks_hit, -p.tasks_hit / p.tasks_seen, p.id))
    return found[:MAX_PROPOSALS], max(0, len(found) - MAX_PROPOSALS)


def _since(lessons: Sequence[Lesson], history: Sequence[Record], workflow: str, signature: str, now: float) -> float | None:
    """From when hits of this cause count, or ``None`` while something already answers it or the owner's no still stands."""
    since = 0.0
    for lesson in lessons:
        if (lesson.workflow, lesson.signature) != (workflow, signature):
            continue
        state = book.status(lesson, history, now)
        if state.applies:
            return None
        if lesson.kind == "ticket":  # an open ticket answers its cause until its fix lands
            if lesson.fixed_at is None:
                return None
            since = max(since, lesson.fixed_at)
            continue
        ended = state.ended_at if state.ended_at is not None else lesson.accepted_at
        if now < ended + TOMBSTONE_DAYS * DAY:
            return None
        since = max(since, ended)
    return since


def _proposal(workflow: str, signature: str, records: Sequence[Record]) -> Proposal | None:
    seen = {r.task for r in records}
    hits = [r for r in records if signature in r.hits]
    tasks, days = {r.task for r in hits}, {int(r.at // DAY) for r in hits}
    spread = bool(hits) and hits[-1].at - hits[0].at >= 2 * DAY
    if len(tasks) < MIN_TASKS or len(tasks) / len(seen) < MIN_RATE:
        return None
    cause = signature.split("/", 1)[1]
    counts = f"{len(tasks)} of {len(seen)} tasks in the last {WINDOW_DAYS:g} days hit {signature}"
    if cause.startswith("gate:") and cause != "gate:other" and spread:
        step = cause.removeprefix("gate:")
        kind, text = "rule", f"Before you finish, run the repo's `{step}` check (`just {step}`) and fix what it reports."
        why = f"{counts}, on {len(days)} different days. Tried on half the tasks first; kept only if those hit it less often."
    else:
        kind, text = "ticket", f"{signature} keeps failing under {workflow}: find and fix the cause."
        burst = (
            "all on one day, which points at the base branch or the environment, not at how agents work"
            if len(days) == 1
            else "not a thing a prompt rule can fix"
        )
        why = f"{counts}; {burst}."
    ident = "P-" + hashlib.sha256(f"{kind}|{workflow}|{signature}|{text}".encode()).hexdigest()[:10]
    return Proposal(ident, kind, workflow, signature, text, why, len(tasks), len(seen), tuple(r.run for r in hits[-5:]))


def report(history: Sequence[Record], lessons: Sequence[Lesson], now: float) -> dict[str, object]:
    """Everything the owner needs on one screen: the proposals, each lesson's state, and what can be deleted from the file."""
    proposals, more = propose(history, lessons, now)
    rows: list[dict[str, object]] = []
    prunable: list[str] = []
    for lesson in lessons:
        state = book.status(lesson, history, now)
        rows.append(
            {
                "id": lesson.id,
                "kind": lesson.kind,
                "workflow": lesson.workflow,
                "signature": lesson.signature,
                "state": state.state,
                "applies": state.applies,
                "reason": state.reason,
            }
        )
        ended = lesson.fixed_at if lesson.kind == "ticket" else state.ended_at if lesson.kind == "rule" else lesson.accepted_at
        if not state.applies and ended is not None and now >= ended + TOMBSTONE_DAYS * DAY:
            prunable.append(lesson.id)
    return {"proposals": [asdict(p) for p in proposals], "more_below_cap": more, "lessons": rows, "prunable": prunable}


def accept(repo: Path, proposal: str, by: str, *, text: str = "", now: float | None = None) -> Lesson:
    """The owner accepts a proposal as shown, or with their own ``text``. This and ``decline`` and ``fixed`` are the only writers."""
    at, path, found = _find(repo, proposal, by, now)
    lesson = Lesson(_lesson_id(found, at), found.kind, found.workflow, found.signature, text.strip() or found.text, at, by)
    if found.blocked:
        raise LearnError(found.blocked)
    if len(lesson.text) > MAX_TEXT_CHARS or "\n" in lesson.text:
        message = f"the text is one line of at most {MAX_TEXT_CHARS} characters; this one has {len(lesson.text)}"
        raise LearnError(message)
    book.save(path, [*book.load(path), lesson])
    return lesson


def decline(repo: Path, proposal: str, by: str, *, now: float | None = None) -> Lesson:
    """The owner says no; the same cause is not proposed again for ``TOMBSTONE_DAYS``."""
    at, path, found = _find(repo, proposal, by, now)
    lesson = Lesson(_lesson_id(found, at), "declined", found.workflow, found.signature, "", at, by)
    book.save(path, [*book.load(path), lesson])
    return lesson


def fixed(repo: Path, lesson: str, *, now: float | None = None) -> Lesson:
    """The owner says a ticket's fix has landed. If the cause comes back after this, it is proposed again."""
    path = repo / LESSONS
    known = book.load(path)
    for i, item in enumerate(known):
        if item.id == lesson and item.kind == "ticket":
            known[i] = replace(item, fixed_at=time.time() if now is None else now)
            book.save(path, known)
            return known[i]
    message = f"no ticket lesson {lesson!r}"
    raise LearnError(message)


def prune(repo: Path, *, now: float | None = None) -> list[str]:
    """The owner deletes every entry that has ended and whose three months of not being proposed again are over."""
    at, path = time.time() if now is None else now, repo / LESSONS
    known = book.load(path)
    gone = report(runs.read(repo / HISTORY), known, at)["prunable"]
    if isinstance(gone, list) and gone:
        book.save(path, [x for x in known if x.id not in gone])
        return [str(x) for x in gone]
    return []


def _find(repo: Path, proposal: str, by: str, now: float | None) -> tuple[float, Path, Proposal]:
    if not by.strip():
        message = "say who accepts or declines (by)"
        raise LearnError(message)
    at, path = time.time() if now is None else now, repo / LESSONS
    proposals, _ = propose(runs.read(repo / HISTORY), book.load(path), at)
    for found in proposals:
        if found.id == proposal:
            return at, path, found
    message = f"no current proposal {proposal!r}; run learn to see what is proposed now"
    raise LearnError(message)


def _lesson_id(found: Proposal, at: float) -> str:
    return "L-" + hashlib.sha256(f"{found.id}|{at}".encode()).hexdigest()[:8]


class Session:
    """One run's part in the loop: which rules it gets, the causes it hits, and its line in the history at the end."""

    def __init__(self, repo: Path, workflow: str, task: str, run_id: str, *, now: float | None = None) -> None:
        self._at = time.time() if now is None else now
        self._history, self._workflow, self._task, self._run = repo / HISTORY, workflow, runs.task_id(task), run_id
        applied, held = book.for_task(book.load(repo / LESSONS), runs.read(self._history), workflow, self._task, self._at)
        self.rules, self.applied, self.held = tuple(x.text for x in applied), tuple(x.id for x in applied), tuple(held)
        self.hits: list[str] = []

    def wrap(self, executors: Mapping[str, Executor]) -> dict[str, Executor]:
        """The same executors, noting each failed attempt's cause and giving agent nodes this run's rules after the task."""
        return {name: self._watched(executor) for name, executor in executors.items()}

    def _watched(self, executor: Executor) -> Executor:
        def run(node: Node, ctx: Context) -> Outcome:
            if node.kind == "agent" and self.rules:
                ctx = replace(ctx, task="\n".join((ctx.task, "", _RULES_HEAD, *(f"- {rule}" for rule in self.rules))))
            outcome = executor(node, ctx)
            if not outcome.ok:
                self.hits += [name for cause in runs.cause_of(node, outcome.output) if (name := f"{node.id}/{cause}") not in self.hits]
            return outcome

        return run

    def finish(self, state: str, *, base: str = "", cost_usd: float | None = None) -> Record:
        record = Record(self._run, self._at, self._task, self._workflow, state, tuple(self.hits), base, cost_usd, self.applied, self.held)
        runs.append(self._history, record)
        return record
