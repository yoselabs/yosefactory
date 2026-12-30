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
import any_yaml
import git_porcelain
import verbs
from sqlite_journal import SqliteJournal

from yosefactory import flow, learn, mlflow_export, usage
from yosefactory.agent import routed
from yosefactory.bootstrap import wanted_slots
from yosefactory.case import CaptureOptions, Case, CasePool, capture, next_number, reserve_number, save_result
from yosefactory.case import load as load_case
from yosefactory.case import run_id as case_run_id
from yosefactory.events import EventLog
from yosefactory.executors import shell
from yosefactory.git_env import for_repo
from yosefactory.github import GhCli
from yosefactory.land import GateRun, Lander, Landing, LandingOptions
from yosefactory.onboard import ALIASES as ONBOARD_ALIASES
from yosefactory.onboard import OnboardVerbs
from yosefactory.owner_verbs import OwnerVerbs
from yosefactory.place import Place
from yosefactory.place import load as load_place
from yosefactory.publish import RunLanding
from yosefactory.routing import DEFAULT, check_tiers, load_routes, routes_path
from yosefactory.runner import RunChangedError, RunRequest, UnsupportedError, check_run_id, recorded_base, recorded_slot, run_plan
from yosefactory.serve.hooks import RunRecord, StartOptions, StoppedError, asking, stoppable
from yosefactory.shape import Finding, RecordError, digest, full_digest, judge, load_review
from yosefactory.shape import load as load_record
from yosefactory.shape.gate import JudgeOptions
from yosefactory.slots import Blocked, NoFreeSlotError, Pool
from yosefactory.steps import ask_owner, named, preflight
from yosefactory.verify import VerifyError, VerifyOptions, failure_report, verify

if TYPE_CHECKING:
    from collections.abc import Mapping

    from any_fence import Fence
    from any_lease import Held
    from any_workflow import Node, Plan

    from yosefactory.runner import Context, Executor, Outcome, Slots
    from yosefactory.shape import Review

__all__ = ["ALIASES", "RunLiveError", "app", "declared_budget", "exit_for"]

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

PLACE_REF = "origin/main"

type Plain = dict[str, object]

_FAILURE_CHARS = 4000
_EX_TEMPFAIL = 75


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
        result = verify(Path(repo).resolve(), VerifyOptions())
        return {"ok": result.ok, "state": result.state, "steps": [asdict(s) for s in result.steps], "failures": failure_report(result)}

    @verbs.read(open_world=False, title="Shape gate: judge a shaped record")
    def shape_gate(self, intake: str, answers: str = "") -> Plain:
        """Judge ``<intake>/record.json`` against ``<intake>/source.txt`` and return the findings, ticket states and digests.

        ``answers`` is a JSON file mapping a decision id to the option id the owner picked. ``<intake>/review.json``,
        when present, is the second reader's review; its objections are findings.
        """
        folder = Path(intake)
        source = (folder / "source.txt").read_bytes().decode("utf-8")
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
            record,
            source,
            _answers(Path(answers)) if answers else None,
            options=JudgeOptions(review=review, record_sha256=hashlib.sha256(raw).hexdigest()),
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

    @verbs.read(
        open_world=False,
        title="Usage per license and model",
        description="What the ledger recorded: launches, tokens, the CLI's own cost figure and which license is exhausted until when.",
    )
    def usage(self, repo: str = ".") -> list[Plain]:
        """List what the ledger recorded: launches, tokens, the CLI's own cost figure and which license is exhausted until when."""
        return usage.report(usage.read(usage.ledger_path(Path(repo).resolve(), os.environ)), time.time())

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Run a workflow on a task in a leased slot")
    async def run(
        self, workflow: str, repo: str, task: str, run_id: str, base: str = "origin/main", *, budget_usd: float | None = None
    ) -> Plain:
        """Run ``workflow`` for ``task`` in ``repo``; run it again with the same ``run_id`` to resume a run that died.

        ``budget_usd`` is a ceiling on what the whole run may spend, retries included; leave it out and the workflow file's own
        ``defaults.budget_usd`` applies, if it sets one; otherwise the run has no cap. Agents run where the repo's
        ``yose.toml`` on ``origin/main`` says: ``direct`` (the default) or ``sandbox``. Licenses, models and waits come from
        the owner's ``~/.config/yose/routes.toml`` when it exists. State ``waiting`` means no license had quota: run again at ``wake_at``.
        What the run did is appended to ``<repo>/.yose/events/<run_id>.jsonl`` as it happens.
        """
        mine = None
        try:
            _validate_run_start(run_id, base)
            mine, where = await asyncio.to_thread(_claim, repo, run_id)
            if mine is None:
                raise RunLiveError(run_id, where)
            setup = await setup_for_run(workflow, repo, base, run_id)
        except (*_NOT_STARTED, *_BAD_START) as exc:
            if mine is not None:
                mine.release()
            return _refused(exc)
        try:
            return await _run(setup, setup.pool, _RunInputs(task, run_id, base, budget_usd))
        except _NOT_STARTED as exc:
            return _refused(exc)
        finally:
            mine.release()

    @verbs.write(destructive=False, idempotent=True, open_world=False, title="Freeze a task as a re-runnable case")
    def case_capture(self, repo: str, task: str, ref: str = "origin/main") -> Plain:
        """Freeze ``task`` at the commit ``ref`` points to now, with a digest of the files bootstrap reads; returns the case id."""
        root = Path(repo).resolve()
        out: Plain = {**asdict(capture(root, ref, task, CaptureOptions(root=root / ".yose" / "cases")))}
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
            setup = await asyncio.to_thread(setup_agent, workflow, repo, frozen.base, fetch=False)
            pool = CasePool(setup.root, frozen, root=cases, number=number)
        except (*_NOT_STARTED, *_BAD_START) as exc:
            return _refused(exc)
        try:
            result = await _run(setup, pool, _RunInputs(frozen.task, rid, frozen.base, budget_usd))
        except _NOT_STARTED as exc:
            return _refused(exc)
        out: Plain = {"case": frozen.id, "trial": number, "run_id": rid, **result}
        save_result(cases, frozen, number, out)
        return out

    @verbs.write(destructive=False, idempotent=True, open_world=False, title="Export finished trials to a local MLflow (optional)")
    def experiment_export(self, repo: str = ".", store: str = mlflow_export.DEFAULT_STORE, experiment: str = "yose") -> Plain:
        """Log every finished trial under ``.yose/cases`` to a local MLflow store, one MLflow run per trial, to compare workflow versions.

        Needs the ``mlflow`` extra (``uv sync --extra mlflow``); the factory works without it.
        ``store`` is a local SQLite URI (default ``<repo>/.yose/mlflow.db``), no server, no telemetry.
        View with ``mlflow server --backend-store-uri <store>``.
        """
        root = Path(repo).resolve()
        rows = mlflow_export.collect(root)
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
        return _plain(await asyncio.to_thread(make_lander(repo).land, pr, head))

    @verbs.write(destructive=True, idempotent=False, open_world=True, title="Land ready pull requests as one batch", surfaces=("cli",))
    async def land_batch(self, prs: str, repo: str = ".") -> list[Plain]:
        """Land several pull requests with one run of the gate: ``prs`` is ``number=head,number=head`` in landing order.

        Each one must pass every rule of ``land pr`` on its own. The ready ones are merged one on top of the other and checked
        once; a red batch is bisected to the pull request that breaks it, which is taken out before the rest is checked again.
        """
        requests = [(int(number), head) for number, _, head in (item.strip().partition("=") for item in prs.split(",") if item.strip())]
        return [_plain(done) for done in await asyncio.to_thread(make_lander(repo).land_many, requests)]

    @verbs.write(destructive=True, idempotent=False, open_world=True, title="Undo a landed commit with a revert", surfaces=("cli",))
    async def land_undo(self, sha: str, repo: str = ".") -> Plain:
        """Revert the commit ``sha`` (full id) that this factory landed: the revert must pass the gate and is a fast-forward."""
        return _plain(await asyncio.to_thread(make_lander(repo).undo, sha))


def _review(file: Path) -> tuple[Review | None, tuple[Finding, ...]]:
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
    answers: dict[object, object] = raw
    return {str(key): str(value) for key, value in answers.items()}


def landing_gate(checkout: Path) -> GateRun:
    try:
        result = verify(checkout, VerifyOptions())
    except VerifyError as exc:
        return GateRun(ok=False, report=str(exc))
    return GateRun(ok=result.ok, report="" if result.ok else failure_report(result))


def landing_environment(ambient: Mapping[str, str]) -> dict[str, str]:
    env = dict(ambient)
    key = env.get("YOSE_LAND_SSH_KEY", "")
    if key:
        env["GIT_SSH_COMMAND"] = f"ssh -i {shlex.quote(key)} -o IdentitiesOnly=yes -o IdentityAgent=none"
        env |= git_porcelain.appended_config(env, [("url.git@github.com:.pushInsteadOf", "https://github.com/")])
    return env


def make_lander(repo: str) -> Lander:
    root = Path(repo).resolve()
    github = GhCli(root)
    options = LandingOptions(github=github, gate=landing_gate, ambient=os.environ, configure_git=landing_environment, ready=github.ready)
    return Lander(root, options)


def _plain(done: Landing) -> Plain:
    return {**asdict(done), "reasons": list(done.reasons)}


def _open_case(repo: str, case: str, trial: int) -> tuple[Path, Case, int]:
    cases = Path(repo).resolve() / ".yose" / "cases"
    frozen = load_case(case, root=cases)
    return cases, frozen, reserve_number(cases, frozen, trial) if trial else next_number(cases, frozen)


def _refused(exc: BaseException) -> Plain:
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
    if name not in {"run", "case_run"} or not isinstance(value, dict):
        return 0
    state = value.get("state")
    return 0 if state == "done" else _EX_TEMPFAIL if state == "waiting" else 2 if state == "refused" else 1


class RunLiveError(Exception):
    def __init__(self, run_id: str, slot: str) -> None:
        where = f"in {slot}" if slot else "in another process"
        super().__init__(f"run {run_id} is running {where}; wait for it to end or stop it before resuming")
        self.run_id = run_id
        self.slot = slot


_NOT_STARTED = (NoFreeSlotError, RunLiveError, RunChangedError, UnsupportedError)
_BAD_START = (ValueError, OSError, subprocess.CalledProcessError, any_workflow.WorkflowError, git_porcelain.GitError)


@dataclass(frozen=True, slots=True)
class _Setup:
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
    default_budget_usd: float | None = None


def _claim(repo: str, run_id: str) -> tuple[Held | None, str]:
    pool = Pool(Path(repo).resolve(), dict(os.environ))
    mine = pool.claim_run(run_id)
    return mine, "" if mine is not None else pool.slot_of(run_id)


def _validate_run_start(run_id: str, base: str) -> None:
    check_run_id(run_id)
    if not base or base.startswith("-"):
        message = f"base {base!r} is not a git revision"
        raise ValueError(message)


def _journal_at(repo: str) -> SqliteJournal | None:
    path = Path(repo).resolve() / ".yose" / "journal.sqlite"
    return SqliteJournal(path) if path.is_file() else None


async def _recorded_base(repo: str, run_id: str) -> str | None:
    journal = await asyncio.to_thread(_journal_at, repo)
    return await recorded_base(journal, run_id) if journal else None


async def setup_for_run(workflow: str, repo: str, base: str, run_id: str) -> _Setup:
    recorded = await _recorded_base(repo, run_id)
    if recorded is None:
        setup = await asyncio.to_thread(setup_agent, workflow, repo, base)
    else:
        setup = await asyncio.to_thread(setup_agent, workflow, repo, recorded, resume=True)
    slot = await recorded_slot(setup.journal, run_id)
    if slot is not None and setup.pool.held(slot):
        raise RunLiveError(run_id, slot)
    return setup


def _remote_branch(base: str) -> str:
    return base.removeprefix("origin/") if base.startswith("origin/") else "main"


def _policy_ref(root: Path, base: str) -> str:
    if base.startswith("origin/"):
        return base
    has_main = subprocess.run(("git", "rev-parse", "--verify", "-q", PLACE_REF), cwd=root, env=for_repo(), capture_output=True, check=False)
    return PLACE_REF if has_main.returncode == 0 else base


def setup_agent(workflow: str, repo: str, base: str, *, fetch: bool = True, resume: bool = False) -> _Setup:
    root = Path(repo).resolve()
    state = root / ".yose"
    home = Path(workflow).resolve().parent
    text = Path(workflow).read_text(encoding="utf-8")
    plan = flow.pinned(any_workflow.compile_plan(any_workflow.load(text)), home)
    pool = Pool(root, dict(os.environ))
    if fetch or resume:
        with pool.setting_up():
            if not resume:
                subprocess.run(("git", "fetch", "origin", _remote_branch(base)), cwd=root, env=for_repo(), check=True)
            pool.ensure(wanted_slots(root), base)
    place = load_place(root, base if resume else _policy_ref(root, base))
    preflight(plan, place, root)
    routes_file = routes_path(os.environ)
    routes = load_routes(routes_file) if routes_file.is_file() else DEFAULT
    wrong = check_tiers([s.node for s in plan.steps if s.node.kind == "agent" and s.node.exec == "prompt"], routes)
    if wrong:
        message = "refused before any paid step: " + "; ".join(wrong)
        raise ValueError(message)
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
        default_budget_usd=declared_budget(text),
    )


def declared_budget(text: str) -> float | None:
    defaults = any_yaml.load_plain(text).get("defaults")
    value = defaults.get("budget_usd") if isinstance(defaults, dict) else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _judged(ledger: Path) -> Executor:
    def execute(node: Node, ctx: Context) -> Outcome:
        outcome = shell(node, ctx)
        if node.kind == "gate":
            usage.append(ledger, usage.gate_row(ctx.run, node.id, ctx.attempt, ok=outcome.ok, at=time.time()))
        return outcome

    return execute


@dataclass(frozen=True, slots=True)
class _RunInputs:
    task: str
    run_id: str
    base: str
    budget_usd: float | None


async def _run(setup: _Setup, pool: Slots, inputs: _RunInputs) -> Plain:
    task, run_id, base = inputs.task, inputs.run_id, inputs.base
    budget_usd = inputs.budget_usd if inputs.budget_usd is not None else setup.default_budget_usd
    claim = setup.fence.take(run_id, "yose")
    record = RunRecord(setup.root, run_id)
    steps = [step.node.id for step in setup.plan.steps]
    plan_ref = {"name": setup.plan.name, "version": setup.plan.version, "digest": setup.plan.digest}
    started = partial(
        record.start,
        StartOptions(
            task=task,
            workflow=setup.workflow,
            base=base,
            budget_usd=budget_usd,
            steps=steps,
            version=flow.version_id(setup.plan),
            plan=plan_ref,
        ),
    )
    await asyncio.to_thread(started)
    session = await asyncio.to_thread(learn.Session, setup.root, Path(setup.workflow).stem, task, run_id)
    try:
        result = await run_plan(
            setup.plan,
            RunRequest(
                task=task,
                run_id=run_id,
                pool=pool,
                base=base,
                journal=setup.journal,
                guard=lambda: setup.fence.check(claim),
                executors=stoppable(
                    session.wrap(
                        {"shell": _judged(setup.ledger), "python": named, **asking({"prompt": setup.prompt, "": ask_owner}, record)}
                    ),
                    record,
                ),
                budget_usd=budget_usd,
                events=EventLog(setup.state / "events" / f"{run_id}.jsonl"),
                place=setup.place,
                home=setup.home,
            ),
        )
    except StoppedError as stopped:
        return {"state": "stopped", "ran": [], "failed_node": str(stopped), "wake_at": None, "parked": "", "outputs": {}}
    except Exception:
        await asyncio.to_thread(record.end, "failed")
        raise
    await asyncio.to_thread(record.end, result.state, result.failed_node)
    await asyncio.to_thread(partial(session.finish, result.state, base=base))
    await asyncio.to_thread(usage.append, setup.ledger, usage.run_row(run_id, result.state, time.time()))
    waiting_on = None
    if result.state == "waiting":
        asked = await asyncio.to_thread(record.asked, result.failed_node)
        waiting_on = "owner" if any(answer is None for _, answer in asked.values()) else "quota"
    landing = await RunLanding(
        root=setup.root, plan=setup.plan, run=run_id, journal=setup.journal, guard=lambda: setup.fence.check(claim), make=make_lander
    ).finish(result)
    return {
        **({"landing": landing} if landing else {}),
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
