"""The factory's interface: each verb declared once, so the command line and the MCP server come from the same list."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shlex
import subprocess
import time
from dataclasses import asdict, dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import any_fence
import any_workflow
import git_porcelain
import verbs
from sqlite_journal import SqliteJournal

from yosefactory import flow, history, learn, lessons, mlflow_export, usage
from yosefactory.agent import routed
from yosefactory.bootstrap import wanted_slots
from yosefactory.case import Case, CasePool, capture, next_number, save_result
from yosefactory.case import load as load_case
from yosefactory.case import run_id as case_run_id
from yosefactory.events import EventLog
from yosefactory.executors import shell
from yosefactory.github import GhCli
from yosefactory.land import GateRun, Lander, Landing
from yosefactory.onboard import ALIASES as ONBOARD_ALIASES
from yosefactory.onboard import OnboardVerbs
from yosefactory.place import Place
from yosefactory.place import load as load_place
from yosefactory.routing import DEFAULT, load_routes, routes_path
from yosefactory.runner import RunChangedError, UnsupportedError, check_run_id, recorded_slot, run_plan
from yosefactory.serve.hooks import RunRecord, StoppedError, asking, stoppable
from yosefactory.shape import Finding, RecordError, digest, full_digest, judge, load_review
from yosefactory.shape import load as load_record
from yosefactory.slots import Blocked, NoFreeSlotError, Pool
from yosefactory.steps import ask_owner, named, preflight
from yosefactory.verify import VerifyError, failure_report, verify

if TYPE_CHECKING:
    from collections.abc import Mapping

    from any_fence import Fence
    from any_lease import Held
    from any_workflow import Node, Plan

    from yosefactory.runner import Context, Executor, Outcome, Slots
    from yosefactory.shape import Review

__all__ = ["ALIASES", "RunLiveError", "app", "exit_for"]

ALIASES = {
    "case_capture": ("case", "capture"),
    "case_run": ("case", "run"),
    "slot_status": ("slot", "status"),
    "workflow_plan": ("workflow", "plan"),
    "gate_verify": ("gate", "verify"),
    "shape_gate": ("shape", "gate"),
    "land_pr": ("land", "pr"),
    "land_batch": ("land", "batch"),
    "land_undo": ("land", "undo"),
    "lesson_accept": ("lesson", "accept"),
    "lesson_decline": ("lesson", "decline"),
    "lesson_fixed": ("lesson", "fixed"),
    "lesson_prune": ("lesson", "prune"),
    **ONBOARD_ALIASES,
}

PLACE_REF = "origin/main"  # the place is the project's, not the run's: a run started from another base cannot pick a looser one

type Plain = dict[str, object]

_FAILURE_CHARS = 4000  # of what the node that stopped the run said: enough to name the cause, short enough to print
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
        """Load a workflow file and print the plan it compiles to; nothing runs.

        ``digest`` covers the file, the prompts it names and the script folders its commands use; ``version`` is the id a run records.
        """
        plan = flow.pinned(
            any_workflow.compile_plan(any_workflow.load(Path(file).read_text(encoding="utf-8"))), Path(file).resolve().parent
        )
        return {"digest": plan.digest, "version": flow.version_id(plan), "steps": [s.node.id for s in plan.steps], "text": plan.render()}

    @verbs.write(destructive=False, idempotent=True, open_world=False, title="Run the repo's gate through blueprint")
    def gate_verify(self, repo: str = ".") -> Plain:
        """Run ``just check`` in ``repo`` and return the result blueprint recorded, with the failed steps' log tails."""
        result = verify(Path(repo).resolve())
        return {"ok": result.ok, "state": result.state, "steps": [asdict(s) for s in result.steps], "failures": failure_report(result)}

    @verbs.read(open_world=False, title="Shape gate: judge a shaped record")
    def shape_gate(self, intake: str, answers: str = "") -> Plain:
        """Judge ``<intake>/record.json`` against ``<intake>/source.txt`` and return the findings, ticket states and digests.

        ``answers`` is a JSON file mapping a decision id to the option id the owner picked. ``<intake>/review.json``,
        when present, is the second reader's review; its objections are findings.
        """
        folder = Path(intake)
        source = (folder / "source.txt").read_bytes().decode("utf-8")  # bytes: newline translation would change the digest
        raw = (folder / "record.json").read_bytes()
        try:
            record = load_record(raw.decode("utf-8"))
        except RecordError as exc:
            shape = asdict(Finding("shape", "record.json", str(exc)))
            text = f"NOT READY: shape: {exc}\n"
            none: Plain = {"tickets": [], "asked": [], "parked": []}
            return {"ok": False, "reviewed": False, "findings": [shape], **none, "digest": text, "full_digest": text}
        review, broken = _review(folder / "review.json")
        verdict = judge(
            record, source, _answers(Path(answers)) if answers else None, review=review, record_sha256=hashlib.sha256(raw).hexdigest()
        )
        verdict = replace(verdict, findings=(*verdict.findings, *broken))
        return {
            "ok": verdict.ok,
            "reviewed": verdict.reviewed,
            "findings": [asdict(f) for f in verdict.findings],
            "tickets": [{"key": t.key, "state": t.state, "waits_on": list(t.waits_on)} for t in verdict.tickets],
            "asked": list(verdict.asked),
            "parked": list(verdict.parked),
            "digest": digest(record, verdict),
            "full_digest": full_digest(record, verdict),
        }

    @verbs.read(open_world=False, title="Usage per license and model")
    def usage(self, repo: str = ".") -> list[Plain]:
        """What the ledger recorded: launches, tokens, the CLI's own cost figure and which license is exhausted until when."""
        return usage.report(usage.read(usage.ledger_path(Path(repo).resolve(), os.environ)), time.time())

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Run a workflow on a task in a leased slot")
    async def run(
        self, workflow: str, repo: str, task: str, run_id: str, base: str = "origin/main", *, budget_usd: float | None = None
    ) -> Plain:
        """Run ``workflow`` for ``task`` in ``repo``; run it again with the same ``run_id`` to resume a run that died.

        ``budget_usd`` caps what one attempt of an agent node may spend; leave it out for no cap. Agents run where the repo's
        ``yose.toml`` on ``origin/main`` says: ``direct`` (the default) or ``sandbox``. Licenses, models and waits come from
        the owner's ``~/.config/yose/routes.toml`` when it exists. State ``waiting`` means no license had quota: run again at ``wake_at``.
        What the run did is appended to ``<repo>/.yose/events/<run_id>.jsonl`` as it happens.
        """
        mine = None
        try:
            check_run_id(run_id)  # before anything is named after it: the fence, the journal, the event file
            if not base or base.startswith("-"):
                message = f"base {base!r} is not a git revision"
                raise ValueError(message)
            # The run's own lock before git is touched: of two starts of one run id, one goes on and the other is told so.
            mine, where = await asyncio.to_thread(_claim, repo, run_id)
            if mine is None:
                raise RunLiveError(run_id, where)
            setup = await asyncio.to_thread(_setup, workflow, repo, base)
            slot = await recorded_slot(setup.journal, run_id)
            if slot is not None and setup.pool.held(slot):
                raise RunLiveError(run_id, slot)
        except (*_NOT_STARTED, *_BAD_START) as exc:
            if mine is not None:
                mine.release()
            return _refused(exc)
        try:
            return await _run(setup, setup.pool, task=task, run_id=run_id, base=base, budget_usd=budget_usd)
        except _NOT_STARTED as exc:  # each is raised before the first node runs
            return _refused(exc)
        finally:
            mine.release()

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

    @verbs.write(destructive=False, idempotent=True, open_world=False, title="Export finished trials to a local MLflow (optional)")
    def experiment_export(
        self, repo: str = ".", store: str = mlflow_export.DEFAULT_STORE, experiment: str = "yose", runs: str = ""
    ) -> Plain:
        """Log every finished trial under ``.yose/cases`` to a local MLflow store, one MLflow run per trial, to compare workflow versions.

        Needs the ``mlflow`` extra (``uv sync --extra mlflow``); the factory works without it.
        ``store`` is a local SQLite URI (default ``<repo>/.yose/mlflow.db``), no server, no telemetry.
        ``runs`` instead reads a folder of ``<arm>-<slug>/{run.json,score.json}`` made by the experiment scorer.
        View with ``mlflow server --backend-store-uri <store>``.
        """
        root = Path(repo).resolve()
        rows = mlflow_export.collect_runs(Path(runs).resolve()) if runs else mlflow_export.collect(root)
        uri = mlflow_export.store_uri(root, store)
        return {"trials": len(rows), "store": uri, **mlflow_export.export(rows, store=uri, experiment=experiment)}

    @verbs.write(destructive=True, idempotent=False, open_world=True, title="Land a pull request on the owner's behalf", surfaces=("cli",))
    async def land_pr(self, pr: int, head: str, repo: str = ".") -> Plain:
        """Merge pull request ``pr`` into its target if its head is still ``head`` and the repo's policy allows it.

        Command line only: no agent reaches it through the MCP server. ``repo`` is the lander's own clone, never one with slots.

        Off unless ``[land]`` in ``yose.toml`` on the target branch says ``enabled = true``. The merge is built on the target's
        current tip, must pass the gate, and is pushed as a fast-forward; one landing runs at a time. A change the policy
        holds comes back ``held``: the owner merges that one themselves.
        """
        return _plain(await asyncio.to_thread(_lander(repo).land, pr, head))

    @verbs.write(destructive=True, idempotent=False, open_world=True, title="Land ready pull requests as one batch", surfaces=("cli",))
    async def land_batch(self, prs: str, repo: str = ".") -> list[Plain]:
        """Land several pull requests with one run of the gate: ``prs`` is ``number=head,number=head`` in landing order.

        Each one must pass every rule of ``land pr`` on its own. The ready ones are merged one on top of the other and checked
        once; a red batch is bisected to the pull request that breaks it, which is taken out before the rest is checked again.
        """
        requests = [(int(number), head) for number, _, head in (item.strip().partition("=") for item in prs.split(",") if item.strip())]
        return [_plain(done) for done in await asyncio.to_thread(_lander(repo).land_many, requests)]

    @verbs.write(destructive=True, idempotent=False, open_world=True, title="Undo a landed commit with a revert", surfaces=("cli",))
    async def land_undo(self, sha: str, repo: str = ".") -> Plain:
        """Revert the commit ``sha`` (full id) that this factory landed: the revert must pass the gate and is a fast-forward."""
        return _plain(await asyncio.to_thread(_lander(repo).undo, sha))


def _review(file: Path) -> tuple[Review | None, tuple[Finding, ...]]:
    """The review beside the record, if any; one that does not load is a finding, not a review."""
    if not file.is_file():
        return None, ()
    try:
        return load_review(file.read_text(encoding="utf-8")), ()
    except RecordError as exc:
        return None, (Finding("intent", "review.json", str(exc)),)


def _answers(file: Path) -> dict[str, str]:
    raw: object = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        message = f"{file}: answers must be a JSON object of decision id to option id"
        raise TypeError(message)
    return {str(key): str(value) for key, value in raw.items()}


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
        where = f"in {slot}" if slot else "in another process"
        super().__init__(f"run {run_id} is running {where}; wait for it to end or stop it before resuming")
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
    ledger: Path
    state: Path
    place: Place
    home: Path
    workflow: str = ""


def _claim(repo: str, run_id: str) -> tuple[Held | None, str]:
    """The run's lock, or ``None`` and the slot it runs in when another process holds it.

    Only the lock and the slots' own notes are read: the journal is the going run's, and a second opener at the moment it is
    made can break the first.
    """
    pool = Pool(Path(repo).resolve(), dict(os.environ))
    mine = pool.claim_run(run_id)
    return mine, "" if mine is not None else pool.slot_of(run_id)


def _setup(workflow: str, repo: str, base: str, *, fetch: bool = True) -> _Setup:
    root = Path(repo).resolve()
    state = root / ".yose"
    home = Path(workflow).resolve().parent
    plan = flow.pinned(any_workflow.compile_plan(any_workflow.load(Path(workflow).read_text(encoding="utf-8"))), home)
    pool = Pool(root, dict(os.environ))
    if fetch:
        with pool.setting_up():  # one start at a time fetches and makes slots: git refuses two that touch the same checkout
            subprocess.run(("git", "fetch", "origin", "main"), cwd=root, check=True)
            pool.ensure(wanted_slots(root), base)
    place = load_place(root, PLACE_REF)
    preflight(plan, place, root)
    routes_file = routes_path(os.environ)  # the owner's, outside every repository: a slot must not name the next run's program
    routes = load_routes(routes_file) if routes_file.is_file() else DEFAULT
    ledger = usage.ledger_path(root, os.environ)
    return _Setup(
        root=root,
        plan=plan,
        pool=pool,
        journal=SqliteJournal(state / "journal.sqlite"),
        fence=any_fence.connect(str(state / "fence.sqlite")),
        prompt=routed(routes, ledger),
        ledger=ledger,
        state=state,
        place=place,
        home=home,
        workflow=str(Path(workflow).resolve()),
    )


class OwnerVerbs:
    """The loop that learns from finished runs. Reading is open to any caller; deciding is the owner's, on the command line only."""

    @verbs.read(open_world=False, title="What the run history suggests changing, and how each accepted lesson is doing")
    def learn(self, repo: str = ".") -> Plain:
        """Count repeated causes in ``repo``'s run history and list at most a few proposals; nothing is written or changed."""
        root = Path(repo).resolve()
        return learn.report(history.read(root / learn.HISTORY), lessons.load(root / learn.LESSONS), time.time())

    @verbs.write(destructive=False, idempotent=False, open_world=False, surfaces=("cli",), title="Accept a proposal")
    def lesson_accept(self, proposal: str, by: str, repo: str = ".", text: str = "") -> Plain:
        """Accept ``proposal`` (an id from ``learn``) into the tracked lessons file; ``text`` replaces a rule's wording."""
        return _lesson(learn.accept(Path(repo).resolve(), proposal, by, text=text))

    @verbs.write(destructive=False, idempotent=False, open_world=False, surfaces=("cli",), title="Decline a proposal")
    def lesson_decline(self, proposal: str, by: str, repo: str = ".") -> Plain:
        """Say no to ``proposal``; the same cause is not proposed again for three months."""
        return _lesson(learn.decline(Path(repo).resolve(), proposal, by))

    @verbs.write(destructive=False, idempotent=True, open_world=False, surfaces=("cli",), title="A ticket's fix has landed")
    def lesson_fixed(self, lesson: str, repo: str = ".") -> Plain:
        """Mark a ticket lesson fixed; if its cause comes back afterwards it is proposed again."""
        return _lesson(learn.fixed(Path(repo).resolve(), lesson))

    @verbs.write(destructive=True, idempotent=True, open_world=False, surfaces=("cli",), title="Delete ended lessons")
    def lesson_prune(self, repo: str = ".") -> list[str]:
        """Delete from the lessons file every entry that ended more than three months ago; returns the ids deleted."""
        return learn.prune(Path(repo).resolve())


def _lesson(lesson: lessons.Lesson) -> Plain:
    out: Plain = {}
    out.update(asdict(lesson))
    return out


def _judged(ledger: Path) -> Executor:
    """The shell executor, with every gate's verdict written to the usage ledger: accepted work is counted from it."""

    def execute(node: Node, ctx: Context) -> Outcome:
        outcome = shell(node, ctx)
        if node.kind == "gate":
            usage.append(ledger, usage.gate_row(ctx.run, node.id, ctx.attempt, ok=outcome.ok, at=time.time()))
        return outcome

    return execute


async def _run(setup: _Setup, pool: Slots, *, task: str, run_id: str, base: str, budget_usd: float | None) -> Plain:
    claim = setup.fence.take(run_id, "yose")  # only after the live check: sooner would cut a live run of this id off from its journal
    record = RunRecord(setup.root, run_id)  # the run's own account of itself in its event file, which the UI server reads
    steps = [step.node.id for step in setup.plan.steps]
    plan_ref = {"name": setup.plan.name, "version": setup.plan.version, "digest": setup.plan.digest}
    started = partial(
        record.start,
        task=task,
        workflow=setup.workflow,
        base=base,
        budget_usd=budget_usd,
        steps=steps,
        version=flow.version_id(setup.plan),
        plan=plan_ref,
    )
    await asyncio.to_thread(started)
    session = await asyncio.to_thread(learn.Session, setup.root, Path(setup.workflow).stem, task, run_id)  # the run's history row
    try:
        result = await run_plan(
            setup.plan,
            task=task,
            run_id=run_id,
            pool=pool,
            base=base,
            journal=setup.journal,
            guard=lambda: setup.fence.check(claim),
            executors=stoppable(
                session.wrap({"shell": _judged(setup.ledger), "python": named, **asking({"prompt": setup.prompt, "": ask_owner}, record)}),
                record,
            ),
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
    await asyncio.to_thread(partial(session.finish, result.state, base=base))
    await asyncio.to_thread(usage.append, setup.ledger, usage.run_row(run_id, result.state, time.time()))
    waiting_on = None
    if result.state == "waiting":  # for whoever starts runs: an owner wait ends with an answer, a quota wait at wake_at
        asked = await asyncio.to_thread(record.asked, result.failed_node)
        waiting_on = "owner" if any(answer is None for _, answer in asked.values()) else "quota"
    return {
        "state": result.state,
        "ran": [list(r) for r in result.ran],
        "failed_node": result.failed_node,
        "failure": result.failure[-_FAILURE_CHARS:],
        "wake_at": result.wake_at,
        "waiting_on": waiting_on,
        "parked": result.parked,
        "outputs": dict(result.outputs),
        "skipped": list(result.skipped),
        "workflow": flow.version_id(setup.plan),
    }


app = verbs.App("yose", version="0", instructions="The AI factory: slots, workflow plans and the gate.")
app.include(Verbs(), group=None)
app.include(OwnerVerbs(), group=None)
app.include(OnboardVerbs(), group=None)
