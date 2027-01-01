from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from any_ticket_loop import Done, Failed, Gone, Running

from yosefactory.feature.building.refs import submission_ref
from yosefactory.feature.jsonx import number, obj, parse_object, text
from yosefactory.feature.record import write_atomic
from yosefactory.loop import carry

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from any_ticket_loop import Outcome
    from any_tracker import Held

    from yosefactory.feature.jsonx import Obj
    from yosefactory.feature.ports import Builder, Event, Integrator, Item, Run

__all__ = ["FeatureRunner"]

_REPORT_TAIL = 1500
_RED = ("conflict", "red", "full_red")


def _report(ref: str) -> str:
    path = Path(ref)
    return path.read_text(encoding="utf-8", errors="replace")[-_REPORT_TAIL:] if path.is_file() else ""


class FeatureRunner:
    def __init__(
        self,
        path: Path,
        feature: str,
        builder: Builder,
        integrator: Integrator,
        items: Callable[[], Sequence[Item]],
    ) -> None:
        self.repo: Path | None = None
        self.path = path
        self.feature = feature
        self.builder = builder
        self.integrator = integrator
        self.items = items
        self.guard: Callable[[Item, str, str], str] | None = None

    def _rows(self) -> dict[str, Obj]:
        raw = parse_object(self.path.read_text(encoding="utf-8")) if self.path.is_file() else {}
        return {k: obj(v) for k, v in raw.items()}

    def _remember(self, run_id: str, task: str, n: int) -> None:
        rows = self._rows()
        rows[run_id] = {"task": task, "n": n}
        write_atomic(self.path, json.dumps(rows, indent=1, sort_keys=True))

    def _notes(self, task: str) -> list[str]:
        notes = [r.report_ref for r in self.builder.runs(task) if r.report_ref]
        notes += [_report(e.ref) for e in self.integrator.events(self.feature) if e.task == task and e.ref and e.kind in _RED]
        sent_back = text(self._rows().get(f"guard:{task}", {}), "text") if f"guard:{task}" in self._rows() else ""
        return list(dict.fromkeys(n for n in [*notes, sent_back] if n))

    def launch(self, task: Held, run_id: str, *, resume: bool) -> None:
        if resume:
            return
        mine = self._rows().get(run_id)
        runs = self.builder.runs(task.key)
        n = len(runs) + 1
        if mine is not None and int(number(mine, "n")) <= len(runs) and not self._reverted(task.key, runs[int(number(mine, "n")) - 1]):
            return
        item = next((i for i in self.items() if i.key == task.key), None)
        if item is None:
            return
        self._remember(run_id, task.key, n)
        self.integrator.expose(self.feature)
        self.builder.start(item, self.integrator.status(self.feature).tip, self._notes(task.key))

    def _reverted(self, task: str, run: Run) -> bool:
        kinds = [e.kind for e in self.integrator.events(self.feature) if e.task == task and (e.head == run.head or e.kind == "reverted")]
        merged = [i for i, k in enumerate(kinds) if k == "merged"]
        return bool(merged) and "reverted" in kinds[merged[-1] :]

    def _run(self, run_id: str) -> Run | None:
        mine = self._rows().get(run_id)
        if mine is None:
            return None
        runs = self.builder.runs(text(mine, "task"))
        n = int(number(mine, "n"))
        return runs[n - 1] if 0 < n <= len(runs) else None

    def poll(self, run_id: str, /) -> Outcome:
        run = self._run(run_id)
        if run is None:
            return Gone("no run was recorded for it")
        if run.state == "failed" and run.changed:
            return self._restart(run_id, run)
        if run.state == "failed":
            return Failed(run.report_ref or "the run failed")
        if run.state == "running":
            return Running()
        return self._landed(run)

    def _restart(self, run_id: str, run: Run) -> Outcome:
        rows = self._rows()
        key = f"restarted/{run.task}/{run.changed}"
        item = next((i for i in self.items() if i.key == run.task), None)
        if key in rows or item is None or run_id not in rows:
            return Failed(f"the workflow changed again after one automatic restart on version {run.changed[:12]}", retry=False)
        n = len(self.builder.runs(run.task)) + 1
        rows[key] = {"from": run.run_id}
        rows[run_id] = {"task": run.task, "n": n}
        write_atomic(self.path, json.dumps(rows, indent=1, sort_keys=True))
        extra = carry.instructions(self.repo, run.run_id) if self.repo is not None else ""
        self.integrator.expose(self.feature)
        self.builder.start(replace(item, body=item.body + extra), self.integrator.status(self.feature).tip, [])
        if self.repo is not None:
            carry.carried_into(self.repo, run.run_id, f"{self.feature}-{run.task.rsplit('/', 1)[-1]}-{n}")
        return Running()

    def _landed(self, run: Run) -> Outcome:
        item = next((i for i in self.items() if i.key == run.task), None)
        problem = self.guard(item, run.head, run.started_from) if self.guard is not None and item is not None else ""
        if problem:
            rows = self._rows()
            rows[f"guard:{run.task}"] = {"text": problem}
            write_atomic(self.path, json.dumps(rows, indent=1, sort_keys=True))
            return Failed(f"sent back before merging: {problem}")
        self.integrator.submit(self.feature, run.task, run.head, run.started_from, submission_ref(self.feature, run.task, run.n))
        self.integrator.step()
        seen: Sequence[Event] = [e for e in self.integrator.events(self.feature) if e.task == run.task and e.head == run.head]
        last = seen[-1].kind if seen else ""
        if last in {"merged", "synced"}:
            return Done(f"merged into the feature branch at {run.head[:12]}")
        if last == "held":
            return Failed("held for the owner: the change touches a protected path", retry=False)
        if last == "reverted":
            broke = [e for e in self.integrator.events(self.feature) if e.task == run.task and e.kind == "full_red"]
            return Failed(f"reverted: the full check broke on this change: {_report(broke[-1].ref) if broke else 'see the report'}")
        if last in _RED:
            return Failed(f"{last}: {_report(seen[-1].ref) or 'see the report'}")
        return Running()

    def stop(self, run_id: str, /) -> None:
        rows = self._rows()
        if rows.pop(run_id, None) is not None:
            write_atomic(self.path, json.dumps(rows, indent=1, sort_keys=True))
