"""The factory's interface: each verb declared once, so the command line and the MCP server come from the same list."""

from __future__ import annotations

import asyncio
import os
import subprocess
import time
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

import any_fence
import any_workflow
import verbs
from sqlite_journal import SqliteJournal

from yosefactory import usage
from yosefactory.agent import routed
from yosefactory.bootstrap import wanted_slots
from yosefactory.executors import shell
from yosefactory.routing import DEFAULT, load_routes, routes_path
from yosefactory.runner import run_plan
from yosefactory.slots import Blocked, Pool
from yosefactory.verify import failure_report, verify

if TYPE_CHECKING:
    from collections.abc import Callable

    from any_workflow import Node, Plan

    from yosefactory.runner import Context, Executor, Outcome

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

    @verbs.read(open_world=False, title="Usage per license and model")
    def usage(self, repo: str = ".") -> list[Plain]:
        """What the ledger recorded: launches, tokens, the CLI's own cost figure and which license is exhausted until when."""
        return usage.report(usage.read(usage.ledger_path(Path(repo).resolve(), os.environ)), time.time())

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Run a workflow on a task in a leased slot")
    async def run(
        self, workflow: str, repo: str, task: str, run_id: str, base: str = "origin/main", *, budget_usd: float | None = None
    ) -> Plain:
        """Run ``workflow`` for ``task`` in ``repo``; run it again with the same ``run_id`` to resume a run that died.

        ``budget_usd`` caps what one attempt of an agent node may spend; leave it out for no cap. Licenses, models and waits come
        from ``<repo>/.yose/routes.toml`` when it exists. State ``waiting`` means no license had quota: run again at ``wake_at``.
        """
        plan, pool, journal, guard, prompt, ledger = await asyncio.to_thread(_setup, workflow, repo, run_id, base)
        result = await run_plan(
            plan,
            task=task,
            run_id=run_id,
            pool=pool,
            base=base,
            journal=journal,
            guard=guard,
            executors={"shell": _judged(ledger), "prompt": prompt},
            budget_usd=budget_usd,
        )
        usage.append(ledger, usage.run_row(run_id, result.state, time.time()))
        return {
            "state": result.state,
            "ran": [list(r) for r in result.ran],
            "failed_node": result.failed_node,
            "wake_at": result.wake_at,
            "outputs": dict(result.outputs),
        }


def _setup(workflow: str, repo: str, run_id: str, base: str) -> tuple[Plan, Pool, SqliteJournal, Callable[[], None], Executor, Path]:
    root = Path(repo).resolve()
    plan = any_workflow.compile_plan(any_workflow.load(Path(workflow).read_text(encoding="utf-8")))
    subprocess.run(("git", "fetch", "origin", "main"), cwd=root, check=True)
    pool = Pool(root, dict(os.environ))
    pool.ensure(wanted_slots(root), base)
    fence = any_fence.connect(str(root / ".yose" / "fence.sqlite"))
    claim = fence.take(run_id, "yose")
    routes_file = routes_path(os.environ)
    config = load_routes(routes_file) if routes_file.is_file() else DEFAULT
    ledger = usage.ledger_path(root, os.environ)
    return plan, pool, SqliteJournal(root / ".yose" / "journal.sqlite"), lambda: fence.check(claim), routed(config, ledger), ledger


def _judged(ledger: Path) -> Executor:
    """The shell executor, with every gate's verdict written to the usage ledger: accepted work is counted from it."""

    def execute(node: Node, ctx: Context) -> Outcome:
        outcome = shell(node, ctx)
        if node.kind == "gate":
            usage.append(ledger, usage.gate_row(ctx.run, node.id, ctx.attempt, ok=outcome.ok, at=time.time()))
        return outcome

    return execute


app = verbs.App("yose", version="0", instructions="The AI factory: slots, workflow plans and the gate.")
app.include(Verbs(), group=None)
