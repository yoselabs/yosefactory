"""The factory's interface: each verb declared once, so the command line and the MCP server come from the same list."""

from __future__ import annotations

import asyncio
import os
import subprocess
from dataclasses import asdict
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import any_fence
import any_workflow
import verbs
from sqlite_journal import SqliteJournal

from yosefactory.agent import agent
from yosefactory.bootstrap import wanted_slots
from yosefactory.executors import shell
from yosefactory.runner import run_plan
from yosefactory.serve.hooks import RunRecord, StoppedError, stoppable
from yosefactory.slots import Blocked, Pool
from yosefactory.verify import failure_report, verify

if TYPE_CHECKING:
    from collections.abc import Callable

    from any_workflow import Plan

__all__ = ["ALIASES", "app"]

ALIASES = {"slot_status": ("slot", "status"), "workflow_plan": ("workflow", "plan"), "gate_verify": ("gate", "verify")}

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
        record, workflow_path = await asyncio.to_thread(_record, workflow, repo, run_id)
        await asyncio.to_thread(partial(record.start, task=task, workflow=workflow_path, base=base, budget_usd=budget_usd))
        try:
            result = await run_plan(
                plan,
                task=task,
                run_id=run_id,
                pool=pool,
                base=base,
                journal=journal,
                guard=guard,
                executors=stoppable({"shell": shell, "prompt": agent}, record),
                budget_usd=budget_usd,
            )
        except StoppedError as stopped:
            return {"state": "stopped", "ran": [], "failed_node": str(stopped), "outputs": {}}
        except Exception:
            record.end("failed")  # the run ended without a verdict from the plan: say so, so no view shows it as running
            raise
        record.end(result.state, result.failed_node)
        return {
            "state": result.state,
            "ran": [list(r) for r in result.ran],
            "failed_node": result.failed_node,
            "outputs": dict(result.outputs),
        }


def _record(workflow: str, repo: str, run_id: str) -> tuple[RunRecord, str]:
    """The run's own account of itself in its event file, which the UI server reads, and the workflow's full path for it."""
    return RunRecord(Path(repo).resolve(), run_id), str(Path(workflow).resolve())


def _setup(workflow: str, repo: str, run_id: str, base: str) -> tuple[Plan, Pool, SqliteJournal, Callable[[], None]]:
    root = Path(repo).resolve()
    plan = any_workflow.compile_plan(any_workflow.load(Path(workflow).read_text(encoding="utf-8")))
    subprocess.run(("git", "fetch", "origin", "main"), cwd=root, check=True)
    pool = Pool(root, dict(os.environ))
    pool.ensure(wanted_slots(root), base)
    fence = any_fence.connect(str(root / ".yose" / "fence.sqlite"))
    claim = fence.take(run_id, "yose")
    return plan, pool, SqliteJournal(root / ".yose" / "journal.sqlite"), lambda: fence.check(claim)


app = verbs.App("yose", version="0", instructions="The AI factory: slots, workflow plans and the gate.")
app.include(Verbs(), group=None)
