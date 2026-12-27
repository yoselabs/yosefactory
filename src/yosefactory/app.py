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
from yosefactory.executors import shell
from yosefactory.github import GhCli
from yosefactory.land import GateRun, Lander, Landing
from yosefactory.runner import run_plan
from yosefactory.slots import Blocked, Pool
from yosefactory.verify import VerifyError, failure_report, verify

if TYPE_CHECKING:
    from collections.abc import Callable

    from any_workflow import Plan

__all__ = ["ALIASES", "app"]

ALIASES = {
    "slot_status": ("slot", "status"),
    "workflow_plan": ("workflow", "plan"),
    "gate_verify": ("gate", "verify"),
    "land_pr": ("land", "pr"),
    "land_undo": ("land", "undo"),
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

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Land a pull request on the owner's behalf")
    async def land_pr(self, pr: int, head: str, repo: str = ".", owner_ok: str = "") -> Plain:
        """Merge pull request ``pr`` into its target if its head is still ``head`` and the repo's policy allows it.

        Off unless ``.config/yose-land.toml`` on the target branch says ``enabled = true``. The merge is built on the target's
        current tip, must pass the gate, and is pushed as a fast-forward; one landing runs at a time. ``owner_ok`` is the
        owner's go-ahead (the head they looked at) for a change the policy holds for them.
        """
        return _plain(await asyncio.to_thread(_lander(repo).land, pr, head, owner_ok=owner_ok))

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Undo a landed commit with a revert")
    async def land_undo(self, sha: str, repo: str = ".") -> Plain:
        """Revert the landed commit ``sha`` on the target: the revert must pass the gate and is pushed as a fast-forward."""
        return _plain(await asyncio.to_thread(_lander(repo).undo, sha))


def _gate(checkout: Path) -> GateRun:
    try:
        result = verify(checkout)
    except VerifyError as exc:
        return GateRun(ok=False, report=str(exc))
    return GateRun(ok=result.ok, report="" if result.ok else failure_report(result))


def _lander(repo: str) -> Lander:
    root = Path(repo).resolve()
    return Lander(root, github=GhCli(root), gate=_gate, ambient=dict(os.environ))


def _plain(done: Landing) -> Plain:
    return {**asdict(done), "reasons": list(done.reasons)}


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
