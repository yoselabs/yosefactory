"""Run a compiled workflow plan: a leased slot, each node by its executor, every finished node journaled, retries back to earlier nodes.

The runner decides order, retries and what is kept; executors decide what a node does. A run that dies is resumed by running
it again with the same ``run_id``: successful nodes and failures that led to workflow retries are replayed. A failure that
belongs to a completed failed/stuck run is tried again; replay keeps the workflow retry budget already spent.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Protocol

import git_porcelain
from any_pipeline import Entry, Journal, fingerprint

from yosefactory import flow, writers
from yosefactory.adapters import Usage
from yosefactory.git_env import for_repo
from yosefactory.place import Place

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from any_pipeline import Fingerprint
    from any_workflow import Node, Plan, Step

    from yosefactory.events import EventLog
    from yosefactory.slots import Lease

__all__ = [
    "Context",
    "Executor",
    "Outcome",
    "RunChangedError",
    "RunResult",
    "Slots",
    "UnsupportedError",
    "check_run_id",
    "recorded_slot",
    "run_plan",
]

_CAPPED = 4000
_HEAD = 500
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SLOT_NODE = "__slot__"
START_NODE = "__start__"
BASE_NODE = "__base__"


class Slots(Protocol):
    """Where a run gets its working folder: ``Pool`` (shared worktrees) or a case's isolated checkouts."""

    def acquire(self, base: str, *, label: str) -> Lease: ...

    def reacquire(self, name: str, *, label: str) -> Lease: ...

    def park(self, lease: Lease, label: str, why: str) -> str: ...

    def shelve(self, lease: Lease, label: str) -> str: ...

    def resume(self, name: str, base: str, *, label: str) -> Lease: ...

    def settled(self, label: str) -> None: ...


class UnsupportedError(Exception):
    """The plan uses something the runner does not run yet; nothing was started."""


@dataclass(frozen=True, slots=True)
class Outcome:
    """``wait_until`` (epoch seconds) says the node could not start yet (no license has quota): nothing is journaled, no attempt is
    spent, and the run stops as ``waiting``. ``final`` says another attempt cannot change this failure (it was there before the
    run touched anything): the node's retry is not taken and the run ends ``failed``.
    Measurements describe the terminal agent launch, with None for figures it did not report; other launches stay in the ledger.
    """

    ok: bool
    output: str
    wait_until: float | None = None
    final: bool = False
    usage: Usage = field(default_factory=Usage)
    cost_usd: float | None = None
    turns: int | None = None
    session: str | None = None


@dataclass(frozen=True, slots=True)
class Context:
    """What an executor is given: the task, the slot it works in, earlier outputs and what the last failure said.

    ``events`` is where an executor records what it does as it happens; ``None`` records nothing. ``place`` is where the project's
    agents and checks run. ``home`` is the folder the workflow file is in: its prompts and check scripts are read from there, not
    from the slot, so the agent working in the slot cannot edit what instructs or judges it; ``None`` means the slot.
    ``base`` is the HEAD recorded at the first lease, kept across resumes independently of check receipts.
    """

    task: str
    slot: Path
    outputs: Mapping[str, str]
    feedback: str
    attempt: int
    run: str
    budget_usd: float | None = None
    events: EventLog | None = None
    place: Place = field(default_factory=Place)
    home: Path | None = None
    receipts: Mapping[str, str] = field(default_factory=dict)  # what earlier checks recorded (``flow.receipts``), for the next check
    base: str = "HEAD"


type Executor = Callable[[Node, Context], Outcome]


@dataclass(frozen=True, slots=True)
class RunResult:
    """``state``: done | failed (a node failed with no retry left) | stuck (two identical failures in a row) | waiting (a node
    could not start before ``wake_at``; run again with the same run id then).
    ``failed_node`` is the node that stopped the run; it is empty when every failure was retried away."""

    state: str
    ran: tuple[tuple[str, int, bool], ...]  # (node id, attempt, ok), in order, journal hits excluded
    outputs: Mapping[str, str] = field(default_factory=dict)
    failed_node: str = ""
    wake_at: float | None = None
    parked: str = ""  # the branch that holds what the run left uncommitted in its slot; empty when it left nothing
    skipped: tuple[str, ...] = ()  # nodes off the branch the run took (their ``when`` was false, or all they depend on was skipped)
    failure: str = ""  # what ``failed_node`` said when it stopped the run: the reason a caller shows


async def run_plan(
    plan: Plan,
    *,
    task: str,
    run_id: str,
    pool: Slots,
    base: str,
    journal: Journal,
    guard: Callable[[], None],
    executors: Mapping[str, Executor],
    budget_usd: float | None = None,
    events: EventLog | None = None,
    place: Place | None = None,
    home: Path | None = None,
) -> RunResult:
    """Run ``plan`` for ``task`` in a leased slot and release the slot at the end, however the run ends.

    ``budget_usd`` caps what one attempt of an agent node may spend; ``None`` sets no cap. ``events``, ``place`` and ``home`` reach
    every executor through its :class:`Context`.
    """
    check_run_id(run_id)
    for step in plan.steps:
        if step.node.foreach:
            message = f"node {step.node.id}: foreach is not run yet"
            raise UnsupportedError(message)
        if step.node.exec not in executors:
            message = f"node {step.node.id}: no executor for {step.node.exec!r}"
            raise UnsupportedError(message)
    try:
        flow.check(plan)
    except ValueError as err:
        raise UnsupportedError(str(err)) from err
    with await _lease(pool, base, run_id, journal, guard) as lease:
        trusted_base = await _starting_base(journal, guard, run_id, lease.path)
        writers.lift(lease.path)
        await _same_start(journal, guard, run_id, plan.digest, task)
        shared = Context(task, lease.path, {}, "", 0, run_id, budget_usd, events, place or Place(), home, base=trusted_base)
        result = await _loop(plan, shared, journal=journal, guard=guard, executors=executors)
        if result.state == "waiting":
            # It may wait for hours and comes back in whatever slot is free then: its work is saved first, the slot is free meanwhile.
            pool.shelve(lease, run_id)
            return result
        # Park the work so the slot is free; a rerun can restore it through pool.resume.
        return replace(result, parked=pool.park(lease, run_id, result.state))


def check_run_id(run_id: str) -> None:
    """Refuse a run id that could be read as shell, a path or an option: it names a branch and a file and is put into commands."""
    if not _RUN_ID.fullmatch(run_id):
        message = f"run id (run_id) {run_id!r}: use letters, digits, '.', '_' and '-', at most 64, starting with a letter or digit"
        raise ValueError(message)


class RunChangedError(Exception):
    """A run id is being resumed with another workflow or task than it started with; nothing was run."""


async def _same_start(journal: Journal, guard: Callable[[], None], run_id: str, digest: str, task: str) -> None:
    """Record what the run started with, or refuse a resume that differs.

    The journal key of every node holds the plan digest and the task, so a resume with either changed would miss every
    entry and run all nodes again in the slot the first start already worked in.
    """
    fp = fingerprint(START_NODE, "", run_id)
    now = json.dumps({"plan": digest, "task": hashlib.sha256(task.encode()).hexdigest()})
    was = next((entry.value for entry in await journal.read(run_id) if entry.fingerprint == fp), None)
    if was is None:
        await journal.append(Entry(run_id, fp, now, time.time()), guard=guard)
    elif was != now:
        what = "workflow" if json.loads(was)["plan"] != digest else "task"
        message = f"run {run_id} started with another {what}; resume it with the same one, or start a new run id"
        raise RunChangedError(message)


async def _starting_base(journal: Journal, guard: Callable[[], None], run_id: str, slot: Path) -> str:
    fp = fingerprint(BASE_NODE, "", run_id)
    recorded = next((entry.value for entry in await journal.read(run_id) if entry.fingerprint == fp), None)
    if recorded is not None:
        return recorded
    ambient = {**for_repo(), **git_porcelain.hardened_env(for_repo())}
    commit = str(git_porcelain.RealRepo(slot, ambient=ambient).commit("HEAD"))
    await journal.append(Entry(run_id, fp, commit, time.time()), guard=guard)
    return commit


async def recorded_slot(journal: Journal, run_id: str) -> str | None:
    """The slot the journal holds for ``run_id``, or None for a run that never leased one."""
    fp = fingerprint(SLOT_NODE, "", run_id)
    held = [entry.value for entry in await journal.read(run_id) if entry.fingerprint == fp]
    return held[-1] if held else None  # the last one: a run that waited may have come back in another slot


async def _lease(pool: Slots, base: str, run_id: str, journal: Journal, guard: Callable[[], None]) -> Lease:
    """The run's slot: the one it recorded if it has one (a resume keeps its own work), else a fresh lease, recorded."""
    recorded = await recorded_slot(journal, run_id)
    lease = pool.acquire(base, label=run_id) if recorded is None else pool.resume(recorded, base, label=run_id)
    try:
        if lease.name != recorded:
            await journal.append(Entry(run_id, fingerprint(SLOT_NODE, "", run_id), lease.name, time.time()), guard=guard)
        pool.settled(run_id)  # only now: a kill before the slot is recorded must find the saved work again
    except BaseException:
        lease.release()
        raise
    return lease


async def _loop(
    plan: Plan, shared: Context, *, journal: Journal, guard: Callable[[], None], executors: Mapping[str, Executor]
) -> RunResult:
    """``shared`` carries what every node of the run gets; outputs, feedback and attempt are set per node."""
    kept = {e.fingerprint: e for e in await journal.read(shared.run)}
    terminal: list[Entry] = []
    steps = plan.steps
    index_of = {s.node.id: i for i, s in enumerate(steps)}
    outputs: dict[str, str] = {}
    ran: list[tuple[str, int, bool]] = []
    attempts: dict[str, int] = {}
    failures: dict[str, int] = {}
    last_failure: dict[str, str] = {}
    skipped: list[str] = []
    feedback, failure_state, failed_node, why = "", "", "", ""
    i = 0
    while i < len(steps):
        step = steps[i]
        node = step.node
        if (
            (failure_state and not node.final)
            or node.id in outputs
            or node.id in skipped
            or _off_branch(node, outputs, skipped, shared.events)
        ):
            i += 1
            continue
        attempt = attempts.get(node.id, 0) + 1
        attempts[node.id] = attempt
        fp = fingerprint(node.id, plan.digest, {"task": shared.task, "outputs": outputs, "feedback": feedback, "attempt": attempt})
        entry = kept.get(fp)
        outcome = _restored(entry.value) if entry is not None else None
        if entry is not None and _ended_failure(entry) in kept:
            outcome = None  # Replay the retry history, but give the failure that stopped it another try.
        if outcome is None:
            guard()  # fenced out since the last node: stop before a launch that could not be recorded, in a slot no longer ours
            outcome = await _execute(
                executors[node.exec],
                node,
                replace(
                    shared,
                    outputs=dict(outputs),
                    feedback=f"Node {failed_node} failed: {why or 'no output was reported'}\n{feedback}" if failure_state else feedback,
                    attempt=attempt,
                    receipts=flow.receipts(plan, outputs),
                ),
            )
            if outcome.wait_until is not None:
                return RunResult("waiting", tuple(ran), outputs, node.id, outcome.wait_until, skipped=tuple(skipped))
            entry = await _record_outcome(journal, guard, shared.run, fp, outcome)
            ran.append((node.id, attempt, outcome.ok))
        if outcome.ok:
            last_failure.pop(node.id, None)  # "the same failure twice in a row" ends at a pass
            outputs[node.id] = outcome.output
            feedback = ""
            i += 1
            continue
        failures[node.id] = failures.get(node.id, 0) + 1  # a retry is spent by a failure, not by a visit another node's retry caused
        state = _failure_state(step, outcome, failures[node.id], last_failure)
        if not state:
            last_failure[node.id] = outcome.output
            feedback = _feedback(node, outcome.output)
            i = index_of[step.back_to]
            outputs, skipped = _rewind(plan, step.back_to, outputs, skipped, failed=bool(failure_state))
            continue
        terminal.extend([entry] if entry is not None else [])
        failure_state, failed_node, why = failure_state or state, failed_node or node.id, why or outcome.output
        i += 1
    await _record_end(journal, guard, terminal)
    return RunResult(failure_state or "done", tuple(ran), outputs, failed_node, skipped=tuple(skipped), failure=why)


def _rewind(plan: Plan, target: str, outputs: dict[str, str], skipped: list[str], *, failed: bool) -> tuple[dict[str, str], list[str]]:
    affected = flow.retry_scope(plan, target, failed=failed)
    return {name: text for name, text in outputs.items() if name not in affected}, [name for name in skipped if name not in affected]


async def _record_outcome(journal: Journal, guard: Callable[[], None], run: str, fp: Fingerprint, outcome: Outcome) -> Entry:
    entry = Entry(run, fp, _kept(outcome), time.time())
    await journal.append(entry, guard=guard)
    return entry


def _ended_failure(entry: Entry) -> Fingerprint:
    # Include the timestamp: an identical failure written by an interrupted rerun is a different entry.
    return fingerprint("__ended_failure__", "", asdict(replace(entry, seq=0)))


async def _record_end(journal: Journal, guard: Callable[[], None], terminal: list[Entry]) -> None:
    for entry in terminal:
        await journal.append(Entry(entry.run, _ended_failure(entry), "", time.time()), guard=guard)


def _failure_state(step: Step, outcome: Outcome, failures: int, last_failure: Mapping[str, str]) -> str:
    """Empty when the workflow retries; otherwise the state that stops this run."""
    same = last_failure.get(step.node.id) == outcome.output and step.node.retry is not None and step.node.retry.stop_if_same
    # The launch's cap was reached, or the failure preceded the run's work: only an explicit rerun may spend again.
    capped = outcome.output.startswith("budget:") or outcome.final
    if step.back_to and failures < step.max_tries and not capped:
        return "stuck" if same else ""
    return "failed"


def _kept(outcome: Outcome) -> str:
    """Keep reported measurements; outcomes without them retain the old journal shape."""
    return json.dumps(
        {
            "ok": outcome.ok,
            "output": outcome.output,
            **({"final": True} if outcome.final else {}),
            **({"usage": asdict(outcome.usage)} if outcome.usage != Usage() else {}),
            **{name: getattr(outcome, name) for name in ("cost_usd", "turns", "session") if getattr(outcome, name) is not None},
        }
    )


def _restored(value: str) -> Outcome:
    """Old entries have no measurements; new entries restore the typed token counts."""
    data = json.loads(value)
    if "usage" in data:
        data["usage"] = Usage(**data["usage"])
    return Outcome(**data)


def _off_branch(node: Node, outputs: Mapping[str, str], skipped: list[str], events: EventLog | None) -> bool:
    """True, and noted in ``skipped``, when the run took another branch than the one ``node`` is on. Nothing is journaled: the
    same outputs decide it the same way on a resume."""
    if not flow.skips(node, outputs, skipped):
        return False
    skipped.append(node.id)
    if events:
        events.write("node", node=node.id, attempt=0, state="skipped")
    return True


async def _execute(executor: Executor, node: Node, ctx: Context) -> Outcome:
    """One attempt of one node, in a worker thread (a node takes minutes: the event loop stays free), with its events."""
    events = ctx.events
    if events:
        events.write("node", node=node.id, attempt=ctx.attempt, state="start")
    try:
        outcome = await asyncio.to_thread(executor, node, ctx)
    except asyncio.CancelledError:
        # The thread cannot be cancelled; what it launched can be stopped, and then the thread returns by itself.
        writers.halt(ctx.slot)
        if events:
            events.write("node", node=node.id, attempt=ctx.attempt, state="end", ok=False, cancelled=True)
        raise
    if events and outcome.wait_until is not None:
        events.write("node", node=node.id, attempt=ctx.attempt, state="waiting", until=outcome.wait_until)
    elif events:
        events.write("node", node=node.id, attempt=ctx.attempt, state="end", ok=outcome.ok)
    return outcome


def _feedback(node: Node, output: str) -> str:
    mode = node.retry.feedback if node.retry else "none"
    if mode == "none":
        return ""
    if not output.strip():
        return f"Node {node.id} failed with no output."
    if mode == "full" or len(output) <= _CAPPED:
        return output
    cut = f"\n[... {len(output) - _CAPPED} characters cut ...]\n"  # the start names what failed, the end holds the last error
    return output[:_HEAD] + cut + output[-(_CAPPED - _HEAD) :]
