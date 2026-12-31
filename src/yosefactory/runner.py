from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import git_porcelain
from any_pipeline import Entry, Journal, fingerprint
from sqlite_journal import SqliteJournal

from yosefactory import bootstrap, flow, writers
from yosefactory.adapters import Usage
from yosefactory.git_env import for_repo
from yosefactory.install import recipes
from yosefactory.place import Place

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from any_pipeline import Fingerprint
    from any_workflow import Node, Plan, Step

    from yosefactory.events import EventLog
    from yosefactory.slots import Lease

__all__ = [
    "Context",
    "Executor",
    "Outcome",
    "RefusedError",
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
PROMPTS_NODE = "__prompts__"


class Slots(Protocol):
    def acquire(self, base: str, *, label: str) -> Lease: ...

    def reacquire(self, name: str, *, label: str) -> Lease: ...

    def park(self, lease: Lease, label: str, why: str, /) -> str: ...

    def shelve(self, lease: Lease, label: str, /) -> str: ...

    def resume(self, name: str, base: str, /, *, label: str) -> Lease: ...

    def settled(self, label: str) -> None: ...


class UnsupportedError(Exception):
    pass


class RefusedError(UnsupportedError, ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Outcome:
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
    receipts: Mapping[str, str] = field(default_factory=dict)
    base: str = "HEAD"
    prompts: Mapping[str, str] | None = None


type Executor = Callable[[Node, Context], Outcome]


@dataclass(frozen=True, slots=True)
class RunResult:
    state: str
    ran: tuple[tuple[str, int, bool], ...]
    outputs: Mapping[str, str] = field(default_factory=dict)
    failed_node: str = ""
    wake_at: float | None = None
    parked: str = ""
    skipped: tuple[str, ...] = ()
    failure: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class RunRequest:
    task: str
    run_id: str
    pool: Slots
    base: str
    journal: Journal
    guard: Callable[[], None]
    executors: Mapping[str, Executor]
    budget_usd: float | None = None
    events: EventLog | None = None
    place: Place | None = None
    home: Path | None = None


async def run_plan(plan: Plan, request: RunRequest) -> RunResult:
    task = request.task
    run_id = request.run_id
    pool = request.pool
    base = request.base
    journal = request.journal
    guard = request.guard
    executors = request.executors
    home = request.home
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
    nodes = [step.node for step in plan.steps]
    for executor in executors.values():
        preflight = getattr(executor, "preflight", None)
        if callable(preflight):
            try:
                preflight(nodes)
            except ValueError as err:
                raise RefusedError(str(err)) from err
    with await _lease(pool, base, run_id, journal, guard) as lease:
        prompts = await _starting_prompts(plan, request, lease.path)
        trusted_base = await _starting_base(journal, guard, run_id, lease.path)
        writers.lift(lease.path)
        await _same_start(journal, guard, run_id, plan.digest, task)
        if failed := await _prepare_slot(lease, journal, guard, run_id):
            return failed
        shared = Context(
            task,
            lease.path,
            {},
            "",
            0,
            run_id,
            request.budget_usd,
            request.events,
            request.place or Place(),
            home,
            base=trusted_base,
            prompts=prompts,
        )
        result = await execute_nodes(plan, shared, journal=journal, guard=guard, executors=executors)
        if result.state == "waiting":
            pool.shelve(lease, run_id)
            return result

        return replace(result, parked=pool.park(lease, run_id, result.state))


def check_run_id(run_id: str) -> None:

    if not _RUN_ID.fullmatch(run_id):
        message = f"run id (run_id) {run_id!r}: use letters, digits, '.', '_' and '-', at most 64, starting with a letter or digit"
        raise ValueError(message)


class RunChangedError(Exception):
    pass


async def _prepare_slot(lease: Lease, journal: Journal, guard: Callable[[], None], run_id: str) -> RunResult | None:
    if not shutil.which("just") or "bootstrap" not in recipes(lease.path):
        return None
    guard()
    try:
        await asyncio.to_thread(bootstrap.prepare, lease)
    except bootstrap.BootstrapError as exc:
        output = f"{exc}:\n{exc.output}"
        await _record_outcome(journal, guard, run_id, fingerprint("__bootstrap__", "", run_id), Outcome(ok=False, output=output))
        return RunResult("failed", (), failed_node="__bootstrap__", failure=output)
    return None


async def _same_start(journal: Journal, guard: Callable[[], None], run_id: str, digest: str, task: str) -> None:

    fp = fingerprint(START_NODE, "", run_id)
    now = json.dumps({"plan": digest, "task": hashlib.sha256(task.encode()).hexdigest()})
    was = next((entry.value for entry in await journal.read(run_id) if entry.fingerprint == fp), None)
    if was is None:
        await journal.append(Entry(run_id, fp, now, time.time()), guard=guard)
    elif was != now:
        what = "workflow" if json.loads(was)["plan"] != digest else "task"
        message = f"run {run_id} started with another {what}; resume it with the same one, or start a new run id"
        raise RunChangedError(message)


def read_prompt(node: Node, folder: Path, *, home: bool) -> str:
    folder = folder.resolve()
    path = (folder / node.prompt).resolve()
    if not path.is_relative_to(folder):
        message = f"prompt {node.prompt!r} is outside {'the workflow folder' if home else 'the slot'}"
        raise ValueError(message)
    return path.read_text(encoding="utf-8")


async def _starting_prompts(plan: Plan, request: RunRequest, slot: Path) -> dict[str, str]:
    journal, guard, run_id, home = request.journal, request.guard, request.run_id, request.home
    entries = await journal.read(run_id)
    fp = fingerprint(PROMPTS_NODE, "", run_id)
    recorded = next((entry.value for entry in entries if entry.fingerprint == fp), None)
    if recorded is not None:
        kept: dict[str, str] = json.loads(recorded)
        return kept
    if home is None and any(entry.fingerprint == fingerprint(START_NODE, "", run_id) for entry in entries):
        message = f"run {run_id} started without fixed prompts; start a new run id"
        raise RunChangedError(message)
    prompts: dict[str, str] = {}
    for step in plan.steps:
        if step.node.prompt:
            try:
                prompts[step.node.id] = read_prompt(step.node, home or slot, home=home is not None)
            except (OSError, ValueError):
                continue
    await journal.append(Entry(run_id, fp, json.dumps(prompts), time.time()), guard=guard)
    return prompts


async def _starting_base(journal: Journal, guard: Callable[[], None], run_id: str, slot: Path) -> str:
    fp = fingerprint(BASE_NODE, "", run_id)
    recorded = next((entry.value for entry in await journal.read(run_id) if entry.fingerprint == fp), None)
    if recorded is not None:
        return recorded
    ambient = {**for_repo(), **git_porcelain.hardened_env(for_repo())}
    commit = str(git_porcelain.RealRepo(slot, ambient=ambient).commit("HEAD"))
    await journal.append(Entry(run_id, fp, commit, time.time()), guard=guard)
    return commit


async def recorded_base(journal: Journal, run_id: str) -> str | None:

    fp = fingerprint(BASE_NODE, "", run_id)
    return next((entry.value for entry in await journal.read(run_id) if entry.fingerprint == fp), None)


def _journal_at(repo: str) -> SqliteJournal | None:
    path = Path(repo).resolve() / ".yose" / "journal.sqlite"
    return SqliteJournal(path) if path.is_file() else None


async def recorded_base_at(repo: str, run_id: str) -> str | None:
    journal = await asyncio.to_thread(_journal_at, repo)
    return await recorded_base(journal, run_id) if journal else None


async def recorded_slot(journal: Journal, run_id: str) -> str | None:

    fp = fingerprint(SLOT_NODE, "", run_id)
    held = [entry.value for entry in await journal.read(run_id) if entry.fingerprint == fp]
    return held[-1] if held else None


async def _lease(pool: Slots, base: str, run_id: str, journal: Journal, guard: Callable[[], None]) -> Lease:

    recorded = await recorded_slot(journal, run_id)
    lease = pool.acquire(base, label=run_id) if recorded is None else pool.resume(recorded, base, label=run_id)
    try:
        if lease.name != recorded:
            await journal.append(Entry(run_id, fingerprint(SLOT_NODE, "", run_id), lease.name, time.time()), guard=guard)
        pool.settled(run_id)
    except BaseException:
        lease.release()
        raise
    return lease


@dataclass(slots=True)
class _Progress:
    outputs: dict[str, str] = field(default_factory=dict)
    ran: list[tuple[str, int, bool]] = field(default_factory=list)
    attempts: dict[str, int] = field(default_factory=dict)
    failures: dict[str, int] = field(default_factory=dict)
    last_failure: dict[str, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    feedback: str = ""
    failure_state: str = ""
    failed_node: str = ""
    why: str = ""
    i: int = 0


async def execute_nodes(
    plan: Plan, shared: Context, *, journal: Journal, guard: Callable[[], None], executors: Mapping[str, Executor]
) -> RunResult:

    kept = {e.fingerprint: e for e in await journal.read(shared.run)}
    terminal: list[Entry] = []
    steps = plan.steps
    index_of = {s.node.id: index for index, s in enumerate(steps)}
    progress = _Progress()
    while progress.i < len(steps):
        step = steps[progress.i]
        node = step.node
        if (
            (progress.failure_state and not node.final)
            or node.id in progress.outputs
            or node.id in progress.skipped
            or _off_branch(node, progress.outputs, progress.skipped, shared.events)
        ):
            progress.i += 1
            continue
        attempt = progress.attempts.get(node.id, 0) + 1
        progress.attempts[node.id] = attempt
        fp = fingerprint(
            node.id, plan.digest, {"task": shared.task, "outputs": progress.outputs, "feedback": progress.feedback, "attempt": attempt}
        )
        entry = kept.get(fp)
        outcome = decode_outcome(entry.value) if entry is not None else None
        if entry is not None and _ended_failure(entry) in kept:
            outcome = None
        if outcome is None:
            guard()
            outcome = await _execute(
                executors[node.exec],
                node,
                replace(
                    shared,
                    outputs=dict(progress.outputs),
                    feedback=f"Node {progress.failed_node} failed: {progress.why or 'no output was reported'}\n{progress.feedback}"
                    if progress.failure_state
                    else progress.feedback,
                    attempt=attempt,
                    receipts=flow.receipts(plan, progress.outputs),
                ),
            )
            if outcome.wait_until is not None:
                return RunResult(
                    "waiting", tuple(progress.ran), progress.outputs, node.id, outcome.wait_until, skipped=tuple(progress.skipped)
                )
            entry = await _record_outcome(journal, guard, shared.run, fp, outcome)
            progress.ran.append((node.id, attempt, outcome.ok))
        if outcome.ok:
            progress.last_failure.pop(node.id, None)
            progress.outputs[node.id] = outcome.output
            progress.feedback = ""
            progress.i += 1
            continue
        progress.failures[node.id] = progress.failures.get(node.id, 0) + 1
        state = _failure_state(step, outcome, progress.failures[node.id], progress.last_failure)
        if not state:
            progress.last_failure[node.id] = outcome.output
            progress.feedback = failure_feedback(node, outcome.output)
            progress.i = index_of[step.back_to]
            progress.outputs, progress.skipped = _rewind(
                plan, step.back_to, progress.outputs, progress.skipped, failed=bool(progress.failure_state)
            )
            continue
        terminal.extend([entry] if entry is not None else [])
        progress.failure_state, progress.failed_node, progress.why = (
            progress.failure_state or state,
            progress.failed_node or node.id,
            progress.why or outcome.output,
        )
        progress.i += 1
    await _record_end(journal, guard, terminal)
    return _result(progress)


def _result(progress: _Progress) -> RunResult:
    return RunResult(
        progress.failure_state or "done",
        tuple(progress.ran),
        progress.outputs,
        progress.failed_node,
        skipped=tuple(progress.skipped),
        failure=progress.why,
    )


def _rewind(plan: Plan, target: str, outputs: dict[str, str], skipped: list[str], *, failed: bool) -> tuple[dict[str, str], list[str]]:
    affected = flow.retry_scope(plan, target, failed=failed)
    return {name: text for name, text in outputs.items() if name not in affected}, [name for name in skipped if name not in affected]


async def _record_outcome(journal: Journal, guard: Callable[[], None], run: str, fp: Fingerprint, outcome: Outcome) -> Entry:
    entry = Entry(run, fp, encode_outcome(outcome), time.time())
    await journal.append(entry, guard=guard)
    return entry


def _ended_failure(entry: Entry) -> Fingerprint:

    return fingerprint("__ended_failure__", "", asdict(replace(entry, seq=0)))


async def _record_end(journal: Journal, guard: Callable[[], None], terminal: list[Entry]) -> None:
    for entry in terminal:
        await journal.append(Entry(entry.run, _ended_failure(entry), "", time.time()), guard=guard)


def _failure_state(step: Step, outcome: Outcome, failures: int, last_failure: Mapping[str, str]) -> str:

    same = last_failure.get(step.node.id) == outcome.output and step.node.retry is not None and step.node.retry.stop_if_same

    capped = outcome.output.startswith("budget:") or outcome.final
    if step.back_to and failures < step.max_tries and not capped:
        return "stuck" if same else ""
    return "failed"


def encode_outcome(outcome: Outcome) -> str:

    return json.dumps(
        {
            "ok": outcome.ok,
            "output": outcome.output,
            **({"final": True} if outcome.final else {}),
            **({"usage": asdict(outcome.usage)} if outcome.usage != Usage() else {}),
            **{name: getattr(outcome, name) for name in ("cost_usd", "turns", "session") if getattr(outcome, name) is not None},
        }
    )


def decode_outcome(value: str) -> Outcome:

    data = json.loads(value)
    if "usage" in data:
        data["usage"] = Usage(**data["usage"])
    return Outcome(**data)


def _off_branch(node: Node, outputs: Mapping[str, str], skipped: list[str], events: EventLog | None) -> bool:

    if not flow.skips(node, outputs, skipped):
        return False
    skipped.append(node.id)
    if events:
        events.write("node", node=node.id, attempt=0, state="skipped")
    return True


async def _execute(executor: Executor, node: Node, ctx: Context) -> Outcome:

    events = ctx.events
    if events:
        events.write("node", node=node.id, attempt=ctx.attempt, state="start")
    try:
        outcome = await asyncio.to_thread(executor, node, ctx)
    except asyncio.CancelledError:
        writers.halt(ctx.slot)
        if events:
            events.write("node", node=node.id, attempt=ctx.attempt, state="end", ok=False, cancelled=True)
        raise
    if events and outcome.wait_until is not None:
        events.write("node", node=node.id, attempt=ctx.attempt, state="waiting", until=outcome.wait_until)
    elif events:
        events.write("node", node=node.id, attempt=ctx.attempt, state="end", ok=outcome.ok)
    return outcome


def failure_feedback(node: Node, output: str) -> str:
    mode = node.retry.feedback if node.retry else "none"
    if mode == "none":
        return ""
    if not output.strip():
        return f"Node {node.id} failed with no output."
    if mode == "full" or len(output) <= _CAPPED:
        return output
    cut = f"\n[... {len(output) - _CAPPED} characters cut ...]\n"
    return output[:_HEAD] + cut + output[-(_CAPPED - _HEAD) :]
