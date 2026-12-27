"""The factory's interface: each verb declared once, so the command line and the MCP server come from the same list."""

from __future__ import annotations

import asyncio
import os
import shlex
import subprocess
import time
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import any_fence
import any_workflow
import git_porcelain
import verbs
from sqlite_journal import SqliteJournal

from yosefactory import usage
from yosefactory.agent import routed
from yosefactory.bootstrap import wanted_slots
from yosefactory.case import Case, CasePool, capture, next_number, save_result
from yosefactory.case import load as load_case
from yosefactory.case import run_id as case_run_id
from yosefactory.events import EventLog
from yosefactory.executors import shell
from yosefactory.github import GhCli
from yosefactory.land import GateRun, Lander, Landing
from yosefactory.place import Place
from yosefactory.place import load as load_place
from yosefactory.routing import DEFAULT, load_routes
from yosefactory.runner import RunChangedError, UnsupportedError, check_run_id, recorded_slot, run_plan
from yosefactory.serve.hooks import RunRecord, StoppedError, stoppable
from yosefactory.slots import Blocked, NoFreeSlotError, Pool
from yosefactory.verify import VerifyError, failure_report, verify

if TYPE_CHECKING:
    from collections.abc import Mapping

    from any_fence import Fence
    from any_workflow import Plan

    from yosefactory.runner import Executor, Slots

__all__ = ["ALIASES", "RunLiveError", "app", "exit_for"]

ALIASES = {
    "case_capture": ("case", "capture"),
    "case_run": ("case", "run"),
    "slot_status": ("slot", "status"),
    "workflow_plan": ("workflow", "plan"),
    "gate_verify": ("gate", "verify"),
    "land_pr": ("land", "pr"),
    "land_undo": ("land", "undo"),
}

type Plain = dict[str, object]

_EX_TEMPFAIL = 75  # as sysexits.h: not done, and running the same command again later is the way on


class Verbs:
    @verbs.read(open_world=False, title="Slots: free, leased or blocked")
    def slot_status(self, repo: str = ".") -> list[Plain]:
        """Every slot of ``repo`` with its state and, when blocked, the files and a prompt to open it in Claude Code."""
        pool = Pool(Path(repo).resolve(), dict(os.environ))
        rows: list[Plain] = []
        for slot in pool.status():
            row: Plain = {"name": slot.name, "path": str(slot.path), "state": slot.state, "files": list(slot.files)}
            if slot.state == "blocked":
                row["prompt"] = Blocked(slot.name, slot.path, slot.files).prompt
            rows.append(row)
        return rows

    @verbs.read(open_world=False, title="Workflow plan (dry run)")
    def workflow_plan(self, file: str) -> Plain:
        """Load a workflow file and print the plan it compiles to, with its digest; nothing runs."""
        plan = any_workflow.compile_plan(any_workflow.load(Path(file).read_text(encoding="utf-8")))
        return {"digest": plan.digest, "steps": [s.node.id for s in plan.steps], "text": plan.render()}

    @verbs.write(destructive=False, idempotent=True, open_world=False, title="Run the repo's gate through blueprint")
    def gate_verify(self, repo: str = ".") -> Plain:
        """Run ``just check`` in ``repo`` and return the result blueprint recorded, with the failed steps' log tails."""
        result = verify(Path(repo).resolve())
        return {"ok": result.ok, "state": result.state, "steps": [asdict(s) for s in result.steps], "failures": failure_report(result)}

    @verbs.read(open_world=False, title="Usage per license and model")
    def usage(self, repo: str = ".") -> list[Plain]:
        """What the ledger recorded: launches, tokens, the CLI's own cost figure and which license is exhausted until when."""
        return usage.report(usage.read(Path(repo).resolve() / ".yose" / usage.LEDGER), time.time())

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Run a workflow on a task in a leased slot")
    async def run(
        self, workflow: str, repo: str, task: str, run_id: str, base: str = "origin/main", *, budget_usd: float | None = None
    ) -> Plain:
        """Run ``workflow`` for ``task`` in ``repo``; run it again with the same ``run_id`` to resume a run that died.

        ``budget_usd`` caps what one attempt of an agent node may spend; leave it out for no cap. Agents run where the repo's
        ``yose.toml`` at ``base`` says: ``direct`` (the default) or ``sandbox``. Licenses, models and waits come from
        ``<repo>/.yose/routes.toml`` when it exists. State ``waiting`` means no license had quota: run again at ``wake_at``.
        What the run did is appended to ``<repo>/.yose/events/<run_id>.jsonl`` as it happens.
        """
        try:
            check_run_id(run_id)  # before anything is named after it: the fence, the journal, the event file
            if not base or base.startswith("-"):
                message = f"base {base!r} is not a git revision"
                raise ValueError(message)
            setup = await asyncio.to_thread(_setup, workflow, repo, base)
            slot = await recorded_slot(setup.journal, run_id)
            if slot is not None and setup.pool.held(slot):
                raise RunLiveError(run_id, slot)
        except (*_NOT_STARTED, *_BAD_START) as exc:
            return _refused(exc)
        try:
            return await _run(setup, setup.pool, task=task, run_id=run_id, base=base, budget_usd=budget_usd)
        except _NOT_STARTED as exc:  # each is raised before the first node runs
            return _refused(exc)

    @verbs.write(destructive=False, idempotent=True, open_world=False, title="Freeze a task as a re-runnable case")
    def case_capture(self, repo: str, task: str, ref: str = "origin/main") -> Plain:
        """Freeze ``task`` at the commit ``ref`` points to now, with a digest of the files bootstrap reads; returns the case id."""
        root = Path(repo).resolve()
        out: Plain = {**asdict(capture(root, ref, task, root=root / ".yose" / "cases"))}
        return out

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Run a workflow on a frozen case (one trial)")
    async def case_run(self, case: str, workflow: str, repo: str, *, trial: int = 0, budget_usd: float | None = None) -> Plain:
        """Run ``workflow`` on a captured case in its own isolated checkout: the same commit, task text and environment every time.

        Each call is a new numbered trial with its own run id; pass ``trial`` to resume a trial that died. The result is written next
        to the trial record under ``.yose/cases/<case>/trials``. A trial is a run like any other: same place, routes, usage ledger
        and event file (named by its run id).
        """
        try:
            cases, frozen, number = await asyncio.to_thread(_open_case, repo, case, trial)
            rid = case_run_id(frozen, number)
            setup = await asyncio.to_thread(_setup, workflow, repo, frozen.base, fetch=False)
            pool = CasePool(setup.root, frozen, root=cases, number=number)
        except (*_NOT_STARTED, *_BAD_START) as exc:
            return _refused(exc)
        try:
            result = await _run(setup, pool, task=frozen.task, run_id=rid, base=frozen.base, budget_usd=budget_usd)
        except _NOT_STARTED as exc:
            return _refused(exc)
        out: Plain = {"case": frozen.id, "trial": number, "run_id": rid, **result}
        save_result(cases, frozen, number, out)
        return out

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Land a pull request on the owner's behalf")
    async def land_pr(self, pr: int, head: str, repo: str = ".") -> Plain:
        """Merge pull request ``pr`` into its target if its head is still ``head`` and the repo's policy allows it.

        Off unless ``[land]`` in ``yose.toml`` on the target branch says ``enabled = true``. The merge is built on the target's
        current tip, must pass the gate, and is pushed as a fast-forward; one landing runs at a time. A change the policy
        holds comes back ``held``: the owner merges that one themselves.
        """
        return _plain(await asyncio.to_thread(_lander(repo).land, pr, head))

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Undo a landed commit with a revert")
    async def land_undo(self, sha: str, repo: str = ".") -> Plain:
        """Revert the commit ``sha`` (full id) that this factory landed: the revert must pass the gate and is a fast-forward."""
        return _plain(await asyncio.to_thread(_lander(repo).undo, sha))


def _gate(checkout: Path) -> GateRun:
    """The gate on a landing candidate. It runs code from the change; ``verify`` gives it the ``check`` environment only."""
    try:
        result = verify(checkout)
    except VerifyError as exc:
        return GateRun(ok=False, report=str(exc))
    return GateRun(ok=result.ok, report="" if result.ok else failure_report(result))


def _land_env(ambient: Mapping[str, str]) -> dict[str, str]:
    """The environment the lander's git runs in. With ``YOSE_LAND_SSH_KEY`` (a private key file, the repo's deploy key), every
    push to GitHub goes over SSH with that key alone, so the lander can be the one identity allowed to update the target."""
    env = dict(ambient)
    key = env.get("YOSE_LAND_SSH_KEY", "")
    if key:
        env["GIT_SSH_COMMAND"] = f"ssh -i {shlex.quote(key)} -o IdentitiesOnly=yes -o IdentityAgent=none"
        env |= git_porcelain.appended_config(env, [("url.git@github.com:.pushInsteadOf", "https://github.com/")])
    return env


def _lander(repo: str) -> Lander:
    root = Path(repo).resolve()
    return Lander(root, github=GhCli(root), gate=_gate, ambient=_land_env(os.environ))


def _plain(done: Landing) -> Plain:
    return {**asdict(done), "reasons": list(done.reasons)}


def _open_case(repo: str, case: str, trial: int) -> tuple[Path, Case, int]:
    cases = Path(repo).resolve() / ".yose" / "cases"
    frozen = load_case(case, root=cases)
    return cases, frozen, trial or next_number(cases, frozen)


def _refused(exc: BaseException) -> Plain:
    """A run that was not started, as a result a caller can read: state ``refused``, the reason in words, and its kind.

    A refusal is an answer, not a crash: over MCP an exception reaches the caller as a trace id only, and "no free slot",
    "this run is live" and a bug would all look the same.
    """
    reason = str(exc) or type(exc).__name__
    if isinstance(exc, NoFreeSlotError) and exc.blocked:
        reason += ": " + "; ".join(f"{b.name} holds {', '.join(b.files[:3])}" for b in exc.blocked)
    if isinstance(exc, subprocess.CalledProcessError):
        reason = f"{shlex.join(str(a) for a in exc.cmd)} exited {exc.returncode}"
    return {
        "state": "refused",
        "reason": reason,
        "kind": type(exc).__name__,
        "ran": [],
        "failed_node": "",
        "wake_at": None,
        "parked": "",
        "outputs": {},
    }


def exit_for(name: str, value: object) -> int:
    """The command line's exit code for a verb's value: 0 for a run that ended done, 1 for failed or stuck, 2 for refused,
    75 (try again later) for waiting."""
    if name not in ("run", "case_run") or not isinstance(value, dict):
        return 0
    state = value.get("state")
    return 0 if state == "done" else _EX_TEMPFAIL if state == "waiting" else 2 if state == "refused" else 1


class RunLiveError(Exception):
    """A run with this id holds its slot right now; starting it again would do nothing but stop it."""

    def __init__(self, run_id: str, slot: str) -> None:
        super().__init__(f"run {run_id} is running in {slot}; wait for it to end or stop it before resuming")
        self.run_id = run_id
        self.slot = slot


# Raised before the first node of a run: nothing was started. The second group is an operator's mistake at the start.
_NOT_STARTED = (NoFreeSlotError, RunLiveError, RunChangedError, UnsupportedError)
_BAD_START = (ValueError, OSError, subprocess.CalledProcessError, any_workflow.WorkflowError, git_porcelain.GitError)


@dataclass(frozen=True, slots=True)
class _Setup:
    """What one run needs besides its task: read once, before anything starts."""

    root: Path
    plan: Plan
    pool: Pool
    journal: SqliteJournal
    fence: Fence
    prompt: Executor
    state: Path
    place: Place
    home: Path
    workflow: str = ""


def _setup(workflow: str, repo: str, base: str, *, fetch: bool = True) -> _Setup:
    root = Path(repo).resolve()
    state = root / ".yose"
    plan = any_workflow.compile_plan(any_workflow.load(Path(workflow).read_text(encoding="utf-8")))
    pool = Pool(root, dict(os.environ))
    if fetch:
        subprocess.run(("git", "fetch", "origin", "main"), cwd=root, check=True)
        pool.ensure(wanted_slots(root), base)
    place = load_place(root, base)
    routes = load_routes(state / "routes.toml") if (state / "routes.toml").is_file() else DEFAULT
    return _Setup(
        root=root,
        plan=plan,
        pool=pool,
        journal=SqliteJournal(state / "journal.sqlite"),
        fence=any_fence.connect(str(state / "fence.sqlite")),
        prompt=routed(routes, state / usage.LEDGER),
        state=state,
        place=place,
        home=Path(workflow).resolve().parent,
        workflow=str(Path(workflow).resolve()),
    )


async def _run(setup: _Setup, pool: Slots, *, task: str, run_id: str, base: str, budget_usd: float | None) -> Plain:
    claim = setup.fence.take(run_id, "yose")  # only after the live check: sooner would cut a live run of this id off from its journal
    record = RunRecord(setup.root, run_id)  # the run's own account of itself in its event file, which the UI server reads
    await asyncio.to_thread(partial(record.start, task=task, workflow=setup.workflow, base=base, budget_usd=budget_usd))
    try:
        result = await run_plan(
            setup.plan,
            task=task,
            run_id=run_id,
            pool=pool,
            base=base,
            journal=setup.journal,
            guard=lambda: setup.fence.check(claim),
            executors=stoppable({"shell": shell, "prompt": setup.prompt}, record),
            budget_usd=budget_usd,
            events=EventLog(setup.state / "events" / f"{run_id}.jsonl"),
            place=setup.place,
            home=setup.home,
        )
    except StoppedError as stopped:
        return {"state": "stopped", "ran": [], "failed_node": str(stopped), "wake_at": None, "parked": "", "outputs": {}}
    except Exception:
        await asyncio.to_thread(record.end, "failed")  # no verdict from the plan: say so, so no view shows it as running
        raise
    await asyncio.to_thread(record.end, result.state, result.failed_node)
    return {
        "state": result.state,
        "ran": [list(r) for r in result.ran],
        "failed_node": result.failed_node,
        "wake_at": result.wake_at,
        "parked": result.parked,
        "outputs": dict(result.outputs),
    }


app = verbs.App("yose", version="0", instructions="The AI factory: slots, workflow plans and the gate.")
app.include(Verbs(), group=None)
