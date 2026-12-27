"""The read model: every file the runner writes, folded into the one snapshot the UI draws.

``refresh`` reads forward in the journal, the event files, the usage ledger and the intent log, and asks the slot pool what is
leased now. ``snapshot`` is a pure function of that state and the clock. The shapes are the UI contract's (``ui/src/packages/contract``):
``RunCard``, ``FloorSlot``, ``CapacityLane``, ``HoldQuestion``, ``RunNeed``, ``CostRow``, ``Ticket``, ``RunStatus``.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from yosefactory.serve import briefing, landing, views
from yosefactory.serve.fold import RunFold
from yosefactory.serve.sources import RUN_ID, JournalTail, JsonlTail, Row, read_from, text

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

__all__ = ["ReadModel", "SlotRow", "Thresholds"]

_GATE_WORDS = ("gate", "verify", "check")
_TITLE = 80


@dataclass(frozen=True, slots=True)
class SlotRow:
    """A slot as the pool reports it now: ``state`` is free | leased | blocked."""

    name: str
    state: str
    files: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Thresholds:
    """Seconds of silence before a live run reads quiet, then maybe stuck; a command in flight earns three times as long."""

    quiet_after: float = 60
    stuck_after: float = 180
    retry_unknown_s: float = 1800


type Slots = Callable[[], Sequence[SlotRow]]
type Tracker = Callable[[str], Row | None]


def no_slots() -> Sequence[SlotRow]:
    return ()


@dataclass(slots=True)
class ReadModel:
    """``slots`` asks the pool; ``tracker`` returns the contract's ``Ticket`` for a run, or ``None`` when it knows none."""

    repo: Path
    slots: Slots = no_slots
    tracker: Tracker | None = None
    pulls: landing.Pulls | None = None
    warnings: Callable[[float], Row] | None = None  # the detector (watch.scan_repo): {warnings: [...], by_run: {...}}
    ledger: Path | None = None  # the usage ledger; the owner keeps it outside the repository (usage.ledger_path)
    thresholds: Thresholds = field(default_factory=Thresholds)
    _runs: dict[str, RunFold] = field(default_factory=dict)
    _tails: dict[str, JsonlTail] = field(default_factory=dict)
    _journal: JournalTail | None = None
    _usage: list[Row] = field(default_factory=list)
    _usage_tail: JsonlTail | None = None
    _intents: list[Row] = field(default_factory=list)
    _intent_tail: JsonlTail | None = None
    _land: list[Row] = field(default_factory=list)
    _land_tail: JsonlTail | None = None
    _landing: Row = field(default_factory=dict)
    _warned: Row = field(default_factory=dict)
    _slot_rows: Sequence[SlotRow] = ()
    _lock: threading.RLock = field(default_factory=threading.RLock)

    @property
    def _dir(self) -> Path:
        return self.repo / ".yose"

    def refresh(self) -> None:
        with self._lock:
            if self._journal is None:
                self._journal = JournalTail(self._dir / "journal.sqlite")
                self._usage_tail = JsonlTail(self.ledger or self._dir / "usage.jsonl")
                self._intent_tail = JsonlTail(self._dir / "intents.jsonl")
                self._land_tail = JsonlTail(self._dir / "land.jsonl")
            for row in self._journal.poll():
                self._fold(row.run).journal(row)
            self._events()
            if self._usage_tail is not None:
                grown = _grown(self._usage, self._usage_tail)  # gate and run rows are other readers' business
                self._usage = [row for row in grown if row.get("kind", "launch") == "launch"]
            if self._intent_tail is not None:
                self._intents = _grown(self._intents, self._intent_tail)
            if self._land_tail is not None:
                self._land = _grown(self._land, self._land_tail)
            self._landing = landing.landing(self.repo, self._land, self.pulls)  # asks GitHub here, not in snapshot
            self._slot_rows = tuple(self.slots())
            if self.warnings is not None:
                self._warned = self.warnings(time.time())

    def _events(self) -> None:
        folder = self._dir / "events"
        for path in sorted(folder.glob("*.jsonl")) if folder.is_dir() else ():
            run = path.stem
            if not RUN_ID.fullmatch(run):
                continue
            tail = self._tails.setdefault(run, JsonlTail(path))
            replaced, lines = tail.poll()
            if replaced:  # the file was replaced: fold the run again from its journal and the new file
                self._runs.pop(run, None)
                for row in self._journal.rows if self._journal else ():
                    if row.run == run:
                        self._fold(run).journal(row)
            for line in lines:
                self._fold(run).event(line)

    def _fold(self, run: str) -> RunFold:
        return self._runs.setdefault(run, RunFold(run))

    # ---- what the HTTP layer asks ----

    def has(self, run: str) -> bool:
        with self._lock:
            return run in self._runs

    def run(self, run: str) -> RunFold | None:
        with self._lock:
            return self._runs.get(run)

    def live(self, run: str) -> bool:
        with self._lock:
            fold = self._runs.get(run)  # a run its runner ended as waiting holds no process: it is not live
            return fold is not None and not fold.result and self._state(fold, self._holders()) in ("running", "hold")

    def events(self, run: str, offset: int) -> Row:
        """New event lines of one run from a byte offset: the answer ``ui/tools/follow.py`` gives, so the same page follows it."""
        path = self._dir / "events" / f"{run}.jsonl"
        new, lines = read_from(path, max(0, offset))
        return {"offset": new, "lines": lines, "name": path.name}

    def journal(self, run: str) -> list[Row]:
        with self._lock:
            return [r.wire() for r in (self._journal.rows if self._journal else ()) if r.run == run]

    def newest(self) -> str:
        with self._lock:
            return max(self._runs.values(), key=lambda f: f.last_at or 0.0).run if self._runs else ""

    # ---- the snapshot ----

    def _holders(self) -> dict[str, str]:
        """Leased slot -> the run that holds it: of the runs without a verdict that name the slot, the one that started last.

        A resumed run writes no new slot entry, so its newest ``run start`` counts as much as the entry itself.
        """
        newest: dict[str, tuple[float, str]] = {}
        for fold in self._runs.values():
            since = max(fold.slot_at or 0.0, fold.run_started_at or 0.0)
            if fold.slot and not fold.result and since >= newest.get(fold.slot, (0.0, ""))[0]:
                newest[fold.slot] = (since, fold.run)
        leased = {s.name for s in self._slot_rows if s.state == "leased"}
        return {slot: run for slot, (_, run) in newest.items() if slot in leased}

    def _state(self, fold: RunFold, holders: dict[str, str]) -> str:
        """The contract's ``RunState``, plus ``ready`` for a run that has not started a node or leased a slot."""
        if fold.result:  # waiting: no license had quota, the run goes on when one opens
            return fold.result if fold.result in ("done", "stuck") else "hold" if fold.result == "waiting" else "failed"
        if holders.get(fold.slot) == fold.run:
            return "hold" if self._open(fold) else "running"
        if not fold.slot and not fold.attempts:
            return "ready"
        return "failed"  # no verdict and nobody holds its slot: the runner is gone; running it again resumes it

    def _answers(self, fold: RunFold) -> dict[str, Row]:
        """Question id -> the intent the runner applied for it, if it was applied after the question was (last) asked."""
        out: dict[str, Row] = {}
        for intent in self._intents:
            state, _, at = fold.acks.get(text(intent, "id"), ("", "", 0.0))
            question = fold.questions.get(text(intent, "question"))
            if state == "applied" and question is not None and at >= question.since:
                out[question.id] = intent
        return out

    def _open(self, fold: RunFold) -> list[str]:
        answered = self._answers(fold)
        return [q for q in fold.questions if q not in answered]

    def _health(self, fold: RunFold, state: str, now: float) -> str:
        if state == "done":
            return "done"
        if state != "running":
            return "blocked"
        patience = 3 if fold.running else 1
        silent = now - (fold.last_at or now)
        if silent >= self.thresholds.stuck_after * patience:
            return "stuck"
        return "quiet" if silent >= self.thresholds.quiet_after * patience else "working"

    def _title(self, fold: RunFold, ticket: Row | None) -> str:
        first = fold.task.strip().splitlines()[0] if fold.task.strip() else ""
        return (text(ticket, "title") if ticket else "") or first[:_TITLE] or fold.run

    def snapshot(self, now: float | None = None) -> Row:
        now = time.time() if now is None else now
        with self._lock:
            holders = self._holders()
            runs: dict[str, Row] = {}
            cards: list[Row] = []
            costs: list[Row] = []
            needs: list[Row] = []
            questions: list[Row] = []
            tickets: dict[str, Row] = {}
            statuses: dict[str, Row] = {}
            stages: dict[str, list[Row]] = {}
            waits: list[Row] = []
            states: dict[str, str] = {}
            lines: list[Row] = []
            by_run = self._warned.get("by_run")
            for fold in sorted(self._runs.values(), key=lambda f: f.started_at or 0.0):
                state = self._state(fold, holders)
                health = self._health(fold, state, now)
                ticket = self.tracker(fold.run) if self.tracker else None
                title = self._title(fold, ticket)
                cards.append(self._card(fold, state, title, holders))
                cost: Row = {"run": fold.run, "spent": fold.cost_usd}
                if fold.budget_usd is not None:
                    cost["budgetUsd"] = fold.budget_usd
                costs.append(cost)
                if (need := self._need(fold, state, health, title)) is not None:
                    needs.append(need)
                questions.extend(self._questions(fold))
                tickets[fold.run] = ticket or {
                    "id": fold.run,
                    "title": title,
                    "status": state,
                    "description": fold.task or "No description in the tracker yet.",
                    "acceptance": [],
                }
                statuses[fold.run] = fold.status() | {"state": state, "health": health}  # health: blocked while it waits on the owner
                asks = bool(self._open(fold))
                stages[fold.run], states[fold.run] = views.stages(fold, state, now, asks=asks), state
                if not asks and (waiting := views.wait(fold, state, self._license(fold.run))) is not None:
                    waits.append(waiting)
                mine = by_run.get(fold.run, []) if isinstance(by_run, dict) and not self._ended(fold.run) else []
                view = {"state": state, "health": health, "title": title, "asks": asks, "plan": self._license(fold.run)}
                view |= {"slot": cards[-1].get("slot", ""), "warnings": [w.get("id") for w in mine if isinstance(w, dict)]}
                lines.append(briefing.run_line(fold, view, self._runs.values(), now))
                runs[fold.run] = {
                    "state": state,
                    "health": health,
                    "node": fold.node,
                    "attempt": fold.attempt,
                    "workflow": fold.workflow,
                    "interrupted": state == "failed" and not fold.result,
                }
            return {
                "at": now,
                "cards": cards,
                "slots": self._floor(holders, runs, tickets, now),
                "queue": [{"id": c["id"], "title": c["title"]} for c in cards if c["lane"] == "ready"],
                "lanes": views.lanes(self._usage, holders, runs, now, self.thresholds.retry_unknown_s),
                "questions": [*questions, *landing.needs(self._landing)],
                "needRuns": needs,
                "costs": costs,
                "tickets": tickets,
                "statuses": statuses,
                "runs": runs,
                "intents": self._intent_rows(),
                "stages": stages,
                "waitingRuns": waits,
                "landing": self._landing or {"enabled": False, "target": "main", "items": []},
                "cases": views.cases(self._dir / "cases", self._runs, states),
                "runLines": lines,
                "warnings": briefing.mark(self._warning_rows(), self._intents),
                "loop": views.loop(self._dir / "loop" / "status.json"),
            }

    def _card(self, fold: RunFold, state: str, title: str, holders: dict[str, str]) -> Row:
        at_gate = any(word in fold.node.lower() for word in _GATE_WORDS)
        lane = {"done": "done", "ready": "ready", "running": "gate" if at_gate else "run"}.get(state, "hold")
        card: Row = {"id": fold.run, "title": title, "lane": lane, "cost": fold.cost_usd}
        if fold.slot and (holders.get(fold.slot) == fold.run or state != "done"):
            card["slot"], card["swim"] = fold.slot, fold.slot
        if fold.budget_usd is not None:
            card["budgetUsd"] = fold.budget_usd
        if failed := fold.failed_node or (fold.last_failed[0] if fold.last_failed and state == "failed" else ""):
            card["failedNode"] = failed
        return card

    def _need(self, fold: RunFold, state: str, health: str, title: str) -> Row | None:
        failed = state in ("failed", "stuck")
        if health != "stuck" and not failed:
            return None
        need: Row = {"id": fold.run, "title": title, "health": health, "silentSince": fold.last_at or 0.0}
        if failed:
            node = fold.failed_node or (fold.last_failed[0] if fold.last_failed else "")
            why = "stopped by the owner" if fold.result == "stopped" else "" if fold.result else "the runner is gone"
            need["failedGate"] = " · ".join(part for part in (node, why) if part) or state
            need["gateAt"] = fold.ended_at or (fold.last_failed[1] if fold.last_failed else fold.last_at) or 0.0
        return need

    def _questions(self, fold: RunFold) -> list[Row]:
        applied = self._answers(fold)
        out: list[Row] = []
        for q in fold.questions.values():
            row: Row = {"id": q.id, "run": fold.run, "prompt": q.prompt, "options": list(q.options), "kind": q.kind, "since": q.since}
            if (intent := applied.get(q.id)) is not None:
                row["answer"] = text(intent, "value") or text(intent, "kind")
            out.append(row)
        return out

    def _floor(self, holders: dict[str, str], runs: dict[str, Row], tickets: dict[str, Row], now: float) -> list[Row]:
        out: list[Row] = []
        for slot in self._slot_rows:
            row: Row = {"id": slot.name, "name": slot.name, "lane": "", "state": "free"}
            run = holders.get(slot.name, "")
            if slot.state == "blocked":
                listed = ", ".join(slot.files[:5])
                row |= {"state": "look", "idleWhy": f"leftovers from an earlier run: {listed}", "problems": len(slot.files)}
            elif slot.state == "leased" and run:
                fold, view = self._runs[run], runs[run]
                row["lane"] = self._license(run)
                row["ticket"] = {"id": run, "title": tickets[run]["title"]}
                row["since"] = fold.node_since or fold.slot_at or now
                if view["state"] == "hold":
                    row |= {"state": "held", "idleWhy": "waits on your answer"}
                elif view["health"] == "stuck":
                    row |= {"state": "stuck", "problems": 1}
                elif not fold.node and not fold.attempts:
                    row |= {"state": "starting", "startup": "claimed · setup"}
                else:
                    row["state"] = "running"
                if fold.node:
                    row["doing"] = f"{fold.node} · attempt {fold.attempt}" if fold.attempt > 1 else fold.node
            elif slot.state == "leased":
                row |= {"state": "running", "doing": "leased by a run this journal does not know"}
            else:
                row["idleWhy"] = "no ready work"
            out.append(row)
        return out

    def _license(self, run: str) -> str:
        return views.license_of(self._usage, run)

    def _intent_rows(self) -> list[Row]:
        out: list[Row] = []
        for intent in self._intents:
            fold = self._runs.get(text(intent, "run"))
            state, note, _ = fold.acks.get(text(intent, "id"), ("pending", "", 0.0)) if fold else ("pending", "", 0.0)
            if text(intent, "kind").endswith("_warning"):
                state = "applied"  # the owner's own word on a warning: nobody else has to confirm it
            out.append({**intent, "state": state, "note": note})
        return out

    def _warning_rows(self) -> list[Row]:
        """The detector's warnings, without those of a run that has ended: nothing is left to act on there."""
        found = self._warned.get("warnings")
        return [w for w in found if isinstance(w, dict) and not self._ended(text(w, "run"))] if isinstance(found, list) else []

    def _ended(self, run: str) -> bool:
        fold = self._runs.get(run)
        return fold is not None and fold.result not in ("", "waiting")

    def warning(self, warning_id: str) -> Row | None:
        """The open warning with that id as the detector last reported it, or ``None``."""
        with self._lock:
            return next((w for w in self._warning_rows() if w.get("id") == warning_id), None)

    def pending(self) -> list[Row]:
        with self._lock:
            return [i for i in self._intent_rows() if i["state"] == "pending"]

    def open_questions(self, run: str) -> dict[str, list[str]]:
        """Question id -> its options, for the questions of ``run`` the runner has not confirmed an answer to."""
        with self._lock:
            fold = self._runs.get(run)
            return {q: list(fold.questions[q].options) for q in self._open(fold)} if fold else {}

    def digest(self, snapshot: Row) -> str:
        """The snapshot without its clock reading: two equal digests mean nothing the UI draws has changed."""
        return json.dumps({k: v for k, v in snapshot.items() if k != "at"}, sort_keys=True, default=str)


def _grown(rows: list[Row], tail: JsonlTail) -> list[Row]:
    replaced, new = tail.poll()
    return new if replaced else [*rows, *new]
