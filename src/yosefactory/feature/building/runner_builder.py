from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from any_slot import Save, SlotError, SlotReusedError

from yosefactory import usage
from yosefactory.feature.building import given_slot
from yosefactory.feature.building.refs import submission_ref
from yosefactory.feature.gitrun import git
from yosefactory.feature.jsonx import items, number, parse_object, text
from yosefactory.feature.ports import Run
from yosefactory.feature.record import write_atomic

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from any_slot import Pool, Slot

    from yosefactory.feature.jsonx import Obj
    from yosefactory.feature.ports import Item
    from yosefactory.loop.procs import Seen

DEFAULT_RUN_BUDGET_USD = 8.0
__all__ = ["DEFAULT_RUN_BUDGET_USD", "RunnerBuilder", "Spawner", "Wiring", "run_argv", "submission_ref", "task_text"]

MAX_LAUNCHES = 3
_BLOCKED_TRIES, _BLOCKED_WAIT_S = 20, 60.0
_TAIL = 1500
_ACTIVE = ("starting", "running", "waiting")
_FINISHED_ALIVE_S = 60.0
_WARN_EVERY_S = 300.0


class Spawner(Protocol):
    def prepare(self, run_id: str, launch: int, argv: Sequence[str]) -> None: ...

    def spawn(self, run_id: str) -> None: ...

    def seen(self, run_id: str, launch: int) -> Seen: ...


@dataclass(frozen=True, slots=True)
class Wiring:
    path: Path
    repo: Path
    workflow: Path
    feature: str
    clock: Callable[[], float] = time.time
    run_budget_usd: float = DEFAULT_RUN_BUDGET_USD
    answered: Callable[[str], bool] = lambda _run: False


def task_text(item: Item, notes: Sequence[str]) -> str:
    earlier = "\n".join(f"- {n}" for n in notes)
    retry = f"\n\nEarlier attempts failed; their reports:\n{earlier}" if notes else ""
    return f"{item.key}: {item.title}\n\n{item.body}\n\nAcceptance:\n{item.acceptance}{retry}"


def run_argv(wiring: Wiring, run_id: str, base: str, task: str) -> list[str]:
    argv = [sys.executable, "-I", "-m", "yosefactory", "run", "--workflow", str(wiring.workflow), "--repo", str(wiring.repo)]
    return [*argv, "--task", task, "--run-id", run_id, "--base", base, "--budget-usd", f"{wiring.run_budget_usd:g}"]


def _run(row: Obj) -> Run:
    state = text(row, "state")
    return Run(
        text(row, "task"),
        int(number(row, "n")),
        "built" if state == "built" else "failed" if state == "failed" else "running",
        text(row, "head"),
        text(row, "started_from"),
        number(row, "cost_usd"),
        text(row, "report_ref"),
        text(row, "run_id"),
        text(row, "changed"),
    )


class RunnerBuilder:
    def __init__(self, wiring: Wiring, pool: Pool, procs: Spawner) -> None:
        self.wiring = wiring
        self.pool = pool
        self.procs = procs
        self.held: dict[str, Slot] = {}
        self._finished_alive: dict[str, tuple[float, float]] = {}

    def _rows(self) -> dict[str, list[Obj]]:
        path = self.wiring.path
        raw = parse_object(path.read_text(encoding="utf-8")) if path.is_file() else {}
        return {k: items(v, k) for k, v in raw.items()}

    def _save(self, rows: dict[str, list[Obj]]) -> None:
        write_atomic(self.wiring.path, json.dumps(rows, indent=1, sort_keys=True))

    def runs(self, task: str, /) -> Sequence[Run]:
        rows = self._tick()
        return [_run(r) for r in rows.get(task, [])]

    def running(self) -> int:
        return sum(1 for rows in self._tick().values() for r in rows if text(r, "state") in {"starting", "running"})

    def start(self, task: Item, base: str, notes: Sequence[str], /) -> Run:
        rows = self._rows()
        n = len(rows.get(task.key, [])) + 1
        short = task.key.rsplit("/", 1)[-1]
        run_id = f"{self.wiring.feature}-{short}-{n}"
        row: Obj = {
            "task": task.key,
            "n": n,
            "run_id": run_id,
            "state": "starting",
            "head": "",
            "started_from": base,
            "cost_usd": 0.0,
            "report_ref": "",
            "launch": 1,
            "task_text": task_text(task, notes),
        }
        rows.setdefault(task.key, []).append(row)
        self._save(rows)
        self._begin(row)
        self._save(rows)
        return _run(row)

    def _begin(self, row: Obj) -> bool:
        self._launch(row, self._slot(row))
        row["state"] = "running"
        return True

    def _launch(self, row: Obj, slot: Slot) -> None:
        run_id, launch = text(row, "run_id"), int(number(row, "launch"))
        given_slot.record(self.wiring.repo, run_id, slot.path)
        argv = run_argv(self.wiring, run_id, text(row, "started_from"), text(row, "task_text"))
        self.procs.prepare(run_id, launch, argv)
        self.procs.spawn(run_id)

    def _slot(self, row: Obj) -> Slot:
        run_id = text(row, "run_id")
        if run_id not in self.held:
            self.held[run_id] = self._reopen(row)
        return self.held[run_id]

    def _tick(self) -> dict[str, list[Obj]]:
        rows = self._rows()
        changed = False
        for runs in rows.values():
            for row in runs:
                if text(row, "state") in _ACTIVE:
                    changed = self._settle(row) or changed
        if changed:
            self._save(rows)
        return rows

    def _settle(self, row: Obj) -> bool:
        run_id, launch = text(row, "run_id"), int(number(row, "launch"))
        state = text(row, "state")
        if state != "running":
            return self._begin(row) if state == "starting" else self._wake(row)
        seen = self.procs.seen(run_id, launch)
        self._watch_finished(run_id, seen)
        if seen.alive:
            return False
        if seen.result is None:
            return self._died(row)
        end = seen.result.state
        if end == "waiting":
            return self._pause(row, seen.result.wake_at, seen.result.waiting_on)
        if end == "done":
            return self._built(row)
        changed = seen.result.detail.strip() if end == "changed" else ""
        why = "the workflow changed while this run was paused" if changed else f"run {end}: {seen.result.failed_node} {seen.result.detail}"
        return self._failed(row, why[-_TAIL:], changed=changed)

    def _watch_finished(self, run_id: str, seen: Seen) -> None:
        if not (seen.alive and seen.result is not None):
            self._finished_alive.pop(run_id, None)
            return
        now = self.wiring.clock()
        first, warned = self._finished_alive.get(run_id, (now, 0.0))
        self._finished_alive[run_id] = (first, warned)
        if now - first >= _FINISHED_ALIVE_S and now - warned >= _WARN_EVERY_S:
            self._finished_alive[run_id] = (first, now)
            why = seen.held_by or "the reason is not known"
            sys.stderr.write(f"feature builder: {run_id} wrote its result {now - first:.0f}s ago but still counts as alive: {why}\n")

    def _died(self, row: Obj) -> bool:
        launch = int(number(row, "launch"))
        if launch >= MAX_LAUNCHES:
            return self._failed(row, "the run process died without a result three times")
        row["launch"] = launch + 1
        self._launch(row, self._slot(row))
        return True

    def _cost(self, run_id: str) -> float:
        path = usage.ledger_path(self.wiring.repo, os.environ)
        return usage.spent(usage.read(path), run_id).usd

    def _built(self, row: Obj) -> bool:
        row["cost_usd"] = self._cost(text(row, "run_id"))
        slot = self._slot(row)
        tip = git(self.wiring.repo, "rev-parse", "--verify", "-q", f"refs/heads/yose/{text(row, 'run_id')}", check=False).stdout.strip()
        head = tip or git(slot.path, "rev-parse", "HEAD").stdout.strip()
        git(self.wiring.repo, "update-ref", submission_ref(self.wiring.feature, text(row, "task"), int(number(row, "n"))), head)
        try:
            slot.finish()
        except SlotError as exc:
            row.update({"state": "failed", "report_ref": f"slot left for a person: {type(exc).__name__}: {exc}"[-_TAIL:]})
            return True
        self.held.pop(text(row, "run_id"), None)
        row.update({"state": "built", "head": head})
        return True

    def _failed(self, row: Obj, why: str, *, changed: str = "") -> bool:
        row["cost_usd"] = self._cost(text(row, "run_id"))
        slot = self._slot(row)
        try:
            slot.finish(Save.KEEP)
        except SlotError as exc:
            why = f"{why}\nslot left for a person: {type(exc).__name__}: {exc}"
        self.held.pop(text(row, "run_id"), None)
        row.update({"state": "failed", "report_ref": why[-_TAIL:], "changed": changed})
        return True

    def _pause(self, row: Obj, wake_at: float | None, waiting_on: str) -> bool:
        slot = self._slot(row)
        slot.finish(Save.PAUSE)
        self.held.pop(text(row, "run_id"), None)
        row.update({"state": "waiting", "wake_at": wake_at or 0.0, "waiting_on": waiting_on})
        return True

    def _reopen(self, row: Obj) -> Slot:
        run_id, base = text(row, "run_id"), text(row, "started_from")
        try:
            return self.pool.resume(run_id, base)
        except SlotReusedError:
            branch = git(self.wiring.repo, "rev-parse", "--verify", "-q", f"yose/{run_id}", check=False)
            return self.pool.acquire(run_id, branch.stdout.strip() or base, ticket=text(row, "task").rsplit("/", 1)[-1])

    def _wake(self, row: Obj) -> bool:
        if text(row, "waiting_on") == "owner":
            if not self.wiring.answered(text(row, "run_id")):
                return False
        elif number(row, "wake_at") > self.wiring.clock():
            return False
        slot = self._reopen(row)
        run_id = text(row, "run_id")
        holder = self._holder(run_id, slot)
        if holder is not None:
            return self._blocked(row, slot, holder)
        self.held[run_id] = slot
        row.update({"state": "running", "launch": int(number(row, "launch")) + 1})
        self._launch(row, slot)
        return True

    def _holder(self, run_id: str, slot: Slot) -> Path | None:
        listing = git(self.wiring.repo, "worktree", "list", "--porcelain").stdout.split("\n\n")
        for block in listing:
            lines = block.splitlines()
            if f"branch refs/heads/yose/{run_id}" in lines and f"worktree {slot.path}" not in lines:
                return Path(lines[0].removeprefix("worktree "))
        return None

    def _blocked(self, row: Obj, slot: Slot, holder: Path) -> bool:
        slot.finish(Save.PAUSE)
        if not git(holder, "status", "--porcelain").stdout.strip():
            git(holder, "checkout", "-q", "--detach")
        tries = int(number(row, "blocked")) + 1
        if tries >= _BLOCKED_TRIES:
            row.update({"state": "failed", "report_ref": "the run's branch stays checked out in another slot; nothing was started"})
            return True
        row.update({"blocked": tries, "waiting_on": "quota", "wake_at": self.wiring.clock() + _BLOCKED_WAIT_S})
        return True
