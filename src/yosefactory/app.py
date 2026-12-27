"""The factory's interface: each verb declared once, so the command line and the MCP server come from the same list."""

from __future__ import annotations

import asyncio
import os
import shlex
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

import any_fence
import any_workflow
import git_porcelain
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
    from collections.abc import Callable, Mapping

    from any_workflow import Plan

__all__ = ["ALIASES", "app"]

ALIASES = {
    "slot_status": ("slot", "status"),
    "workflow_plan": ("workflow", "plan"),
    "gate_verify": ("gate", "verify"),
    "land_pr": ("land", "pr"),
    "land_batch": ("land", "batch"),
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

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Land a pull request on the owner's behalf", surfaces=("cli",))
    async def land_pr(self, pr: int, head: str, repo: str = ".") -> Plain:
        """Merge pull request ``pr`` into its target if its head is still ``head`` and the repo's policy allows it.

        Command line only: no agent reaches it through the MCP server. ``repo`` is the lander's own clone, never one with slots.

        Off unless ``.config/yose-land.toml`` on the target branch says ``enabled = true``. The merge is built on the target's
        current tip, must pass the gate, and is pushed as a fast-forward; one landing runs at a time. A change the policy
        holds comes back ``held``: the owner merges that one themselves.
        """
        return _plain(await asyncio.to_thread(_lander(repo).land, pr, head))

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Land ready pull requests as one batch", surfaces=("cli",))
    async def land_batch(self, prs: str, repo: str = ".") -> list[Plain]:
        """Land several pull requests with one run of the gate: ``prs`` is ``number=head,number=head`` in landing order.

        Each one must pass every rule of ``land pr`` on its own. The ready ones are merged one on top of the other and checked
        once; a red batch is bisected to the pull request that breaks it, which is taken out before the rest is checked again.
        """
        requests = [(int(number), head) for number, _, head in (item.strip().partition("=") for item in prs.split(",") if item.strip())]
        return [_plain(done) for done in await asyncio.to_thread(_lander(repo).land_many, requests)]

    @verbs.write(destructive=False, idempotent=True, open_world=True, title="Undo a landed commit with a revert", surfaces=("cli",))
    async def land_undo(self, sha: str, repo: str = ".") -> Plain:
        """Revert the commit ``sha`` (full id) that this factory landed: the revert must pass the gate and is a fast-forward."""
        return _plain(await asyncio.to_thread(_lander(repo).undo, sha))


_GATE_ENV = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME")


def _spawn_clean(argv: tuple[str, ...], cwd: Path) -> int:
    """The gate with a small environment: it runs code from the change, so no token or agent socket of the lander reaches it."""
    env = {name: os.environ[name] for name in _GATE_ENV if name in os.environ}
    return subprocess.run(argv, cwd=cwd, env=env, check=False).returncode


def _gate(checkout: Path) -> GateRun:
    try:
        result = verify(checkout, spawn=_spawn_clean)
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
