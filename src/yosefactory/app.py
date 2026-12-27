"""The factory's interface: each verb declared once, so the command line and the MCP server come from the same list."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
from dataclasses import asdict, replace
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
from yosefactory.shape import Finding, RecordError, digest, full_digest, judge, load, load_review
from yosefactory.slots import Blocked, Pool
from yosefactory.verify import failure_report, verify

if TYPE_CHECKING:
    from collections.abc import Callable

    from any_workflow import Plan

    from yosefactory.shape import Review

__all__ = ["ALIASES", "app"]

ALIASES = {
    "slot_status": ("slot", "status"),
    "workflow_plan": ("workflow", "plan"),
    "gate_verify": ("gate", "verify"),
    "shape_gate": ("shape", "gate"),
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
            record = load(raw.decode("utf-8"))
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
