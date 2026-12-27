"""The factory's interface: each verb declared once, so the command line and the MCP server come from the same list."""

from __future__ import annotations

import asyncio
import os
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

import any_fence
import any_workflow
import verbs
from sqlite_journal import SqliteJournal

from yosefactory.agent import agent
from yosefactory.bootstrap import wanted_slots
from yosefactory.case import Case, CasePool, capture, load, next_number, run_id, save_result
from yosefactory.executors import shell
from yosefactory.runner import run_plan
from yosefactory.slots import Blocked, Pool
from yosefactory.verify import failure_report, verify

if TYPE_CHECKING:
    from collections.abc import Callable

    from any_workflow import Plan

__all__ = ["ALIASES", "app"]

ALIASES = {
    "case_capture": ("case", "capture"),
    "case_run": ("case", "run"),
    "slot_status": ("slot", "status"),
    "workflow_plan": ("workflow", "plan"),
    "gate_verify": ("gate", "verify"),
}

type Plain = dict[str, object]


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

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Run a workflow on a task in a leased slot")
    async def run(
        self, workflow: str, repo: str, task: str, run_id: str, base: str = "origin/main", *, budget_usd: float | None = None
    ) -> Plain:
        """Run ``workflow`` for ``task`` in ``repo``; run it again with the same ``run_id`` to resume a run that died.

        ``budget_usd`` caps what one attempt of an agent node may spend; leave it out for no cap.
        """
        plan, pool, journal, guard = await asyncio.to_thread(_setup, workflow, repo, run_id, base)
        result = await run_plan(
            plan,
            task=task,
            run_id=run_id,
            pool=pool,
            base=base,
            journal=journal,
            guard=guard,
            executors={"shell": shell, "prompt": agent},
            budget_usd=budget_usd,
        )
        return {
            "state": result.state,
            "ran": [list(r) for r in result.ran],
            "failed_node": result.failed_node,
            "outputs": dict(result.outputs),
        }

    @verbs.write(destructive=False, idempotent=True, open_world=False, title="Freeze a task as a re-runnable case")
    def case_capture(self, repo: str, task: str, ref: str = "origin/main") -> Plain:
        """Freeze ``task`` at the commit ``ref`` points to now, with a digest of the files bootstrap reads; returns the case id."""
        root = Path(repo).resolve()
        case = capture(root, ref, task, root=root / ".yose" / "cases")
        out: Plain = {**asdict(case)}
        return out

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Run a workflow on a frozen case (one trial)")
    async def case_run(self, case: str, workflow: str, repo: str, *, trial: int = 0, budget_usd: float | None = None) -> Plain:
        """Run ``workflow`` on a captured case in its own isolated checkout: the same commit, task text and environment every time.

        Each call is a new numbered trial with its own run id; pass ``trial`` to resume a trial that died. The result is written next
        to the trial record under ``.yose/cases/<case>/trials``.
        """
        root, cases, frozen, number = await asyncio.to_thread(_open_case, repo, case, trial)
        rid = run_id(frozen, number)
        plan, _, journal, guard = await asyncio.to_thread(_setup, workflow, repo, rid, frozen.base, fetch=False)
        result = await run_plan(
            plan,
            task=frozen.task,
            run_id=rid,
            pool=CasePool(root, frozen, root=cases, number=number),
            base=frozen.base,
            journal=journal,
            guard=guard,
            executors={"shell": shell, "prompt": agent},
            budget_usd=budget_usd,
        )
        out: Plain = {
            "case": frozen.id,
            "trial": number,
            "run_id": rid,
            "state": result.state,
            "ran": [list(r) for r in result.ran],
            "failed_node": result.failed_node,
            "outputs": dict(result.outputs),
        }
        save_result(cases, frozen, number, out)
        return out


def _open_case(repo: str, case: str, trial: int) -> tuple[Path, Path, Case, int]:
    root = Path(repo).resolve()
    cases = root / ".yose" / "cases"
    frozen = load(case, root=cases)
    return root, cases, frozen, trial or next_number(cases, frozen)


def _setup(workflow: str, repo: str, run_id: str, base: str, *, fetch: bool = True) -> tuple[Plan, Pool, SqliteJournal, Callable[[], None]]:
    root = Path(repo).resolve()
    plan = any_workflow.compile_plan(any_workflow.load(Path(workflow).read_text(encoding="utf-8")))
    pool = Pool(root, dict(os.environ))
    if fetch:
        subprocess.run(("git", "fetch", "origin", "main"), cwd=root, check=True)
        pool.ensure(wanted_slots(root), base)
    fence = any_fence.connect(str(root / ".yose" / "fence.sqlite"))
    claim = fence.take(run_id, "yose")
    return plan, pool, SqliteJournal(root / ".yose" / "journal.sqlite"), lambda: fence.check(claim)


app = verbs.App("yose", version="0", instructions="The AI factory: slots, workflow plans and the gate.")
app.include(Verbs(), group=None)
