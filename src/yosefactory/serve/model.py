from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from yosefactory.serve import briefing, landing, outcome, views
from yosefactory.serve.fold import RunFold
from yosefactory.serve.sources import GATE, RUN_ID, JournalTail, JsonlTail, Row, num, read_from, text

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from pathlib import Path

    from yosefactory.serve.visits import Visits

__all__ = ["ReadModel", "SlotRow", "Thresholds"]

_GATE_WORDS = ("gate", "verify", "check")


@dataclass(frozen=True, slots=True)
class SlotRow:
    name: str
    state: str
    files: tuple[str, ...] = ()
    owner: str = ""
    ticket: str = ""
    why: str = ""


@dataclass(frozen=True, slots=True)
class Thresholds:
    quiet_after: float = 60
    stuck_after: float = 180
    retry_unknown_s: float = 1800


type Slots = Callable[[], Sequence[SlotRow]]
type Tracker = Callable[[str], Row | None]


def no_slots() -> Sequence[SlotRow]:
    return ()


@dataclass(slots=True)
class _Snapshot:
    runs: dict[str, Row] = field(default_factory=dict)
    cards: list[Row] = field(default_factory=list)
    costs: list[Row] = field(default_factory=list)
    needs: list[Row] = field(default_factory=list)
    questions: list[Row] = field(default_factory=list)
    tickets: dict[str, Row] = field(default_factory=dict)
    statuses: dict[str, Row] = field(default_factory=dict)
    stages: dict[str, list[Row]] = field(default_factory=dict)
    waits: list[Row] = field(default_factory=list)
    states: dict[str, str] = field(default_factory=dict)
    lines: list[Row] = field(default_factory=list)
    gates: dict[str, Row] = field(default_factory=dict)


@dataclass(slots=True)
class ReadModel:
    repo: Path
    slots: Slots = no_slots
    tracker: Tracker | None = None
    pulls: landing.Pulls | None = None
    warnings: Callable[[float], Row] | None = None
    ledger: Path | None = None
    pool: str = ""
    visits: Visits | None = None
    codex: Callable[[], Sequence[Row]] | None = None
    parked: Callable[[], Collection[str]] | None = None
    configured: Callable[[], Sequence[Row]] | None = None
    task_states: dict[str, str] = field(default_factory=dict)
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
                grown = _grown(self._usage, self._usage_tail)
                self._usage = [row for row in grown if row.get("kind", "launch") == "launch"]
            self._spend()
            if self._intent_tail is not None:
                self._intents = _grown(self._intents, self._intent_tail)
            if self._land_tail is not None:
                self._land = _grown(self._land, self._land_tail)
            self._landing = landing.landing(self.repo, self._land, self.pulls)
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
            if replaced:
                self._runs.pop(run, None)
                for row in self._journal.rows if self._journal else ():
                    if row.run == run:
                        self._fold(run).journal(row)
            for line in lines:
                self._fold(run).event(line)

    def _fold(self, run: str) -> RunFold:
        return self._runs.setdefault(run, RunFold(run))

    def has(self, run: str) -> bool:
        with self._lock:
            return run in self._runs

    def run(self, run: str) -> RunFold | None:
        with self._lock:
            return self._runs.get(run)

    def live(self, run: str) -> bool:
        with self._lock:
            fold = self._runs.get(run)
            return fold is not None and not fold.result and self._state(fold, self._holders()) in {"running", "hold"}

    def events(self, run: str, offset: int) -> Row:
        path = self._dir / "events" / f"{run}.jsonl"
        new, lines = read_from(path, max(0, offset))
        return {"offset": new, "lines": lines, "name": path.name}

    def journal(self, run: str) -> list[Row]:
        with self._lock:
            return [r.wire() for r in (self._journal.rows if self._journal else ()) if r.run == run]

    def newest(self) -> str:
        with self._lock:
            return max(self._runs.values(), key=lambda f: f.last_at or 0.0).run if self._runs else ""

    def set_tasks(self, states: dict[str, str]) -> None:
        with self._lock:
            self.task_states = dict(states)

    def replaced(self, run: str) -> bool:
        with self._lock:
            fold = self._runs.get(run)
            return fold is not None and bool(outcome.replaced_by(fold, self._runs.values(), self.task_states))

    def _holders(self) -> dict[str, str]:
        newest: dict[str, tuple[float, str]] = {}
        for fold in self._runs.values():
            since = max(fold.slot_at or 0.0, fold.run_started_at or 0.0)
            if fold.slot and not fold.result and since >= newest.get(fold.slot, (0.0, ""))[0]:
                newest[fold.slot] = (since, fold.run)
        leased = {s.name for s in self._slot_rows if s.state == "leased"}
        held = {slot: run for slot, (_, run) in newest.items() if slot in leased}
        for slot in self._slot_rows:
            if slot.state == "leased" and slot.owner and slot.owner in self._runs:
                held[slot.name] = slot.owner
        return held

    def _state(self, fold: RunFold, holders: dict[str, str]) -> str:
        if fold.result:
            return fold.result if fold.result in {"done", "stuck"} else "hold" if fold.result == "waiting" else "failed"
        if holders.get(fold.slot) == fold.run:
            return "hold" if self._open(fold) else "running"
        if not fold.slot and not fold.attempts:
            return "ready"
        return "failed"

    def _answers(self, fold: RunFold) -> dict[str, Row]:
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
        return (text(ticket, "title") if ticket else "") or briefing.split_task(fold.task)[0] or fold.run

    def snapshot_tree(self, now: float | None = None) -> Row:
        now = time.time() if now is None else now
        with self._lock:
            holders = self._holders()
            snapshot = _Snapshot()
            for fold in sorted(self._runs.values(), key=lambda f: f.started_at or 0.0):
                self._fold_into(snapshot, fold, holders, now)
            return {
                "at": now,
                "cards": snapshot.cards,
                "slots": self._floor(holders, snapshot.runs, snapshot.tickets, now),
                "queue": [{"id": c["id"], "title": c["title"]} for c in snapshot.cards if c["lane"] == "ready"],
                "lanes": views.with_codex(
                    views.with_configured(
                        views.lanes(self._usage, holders, snapshot.runs, now, self.thresholds.retry_unknown_s),
                        self.configured() if self.configured else (),
                    ),
                    self.codex() if self.codex else (),
                    now,
                ),
                "spend": views.spend(self._usage, now),
                "waiting": [
                    {"kind": "pull", "id": n["id"], "title": n["prompt"], "since": n["since"], "why": "merge", "url": n.get("url", "")}
                    for n in landing.needs(self._landing)
                ],
                "visit": {"last": self.visits.before() if self.visits else None},
                "questions": [*snapshot.questions, *landing.needs(self._landing)],
                "needRuns": snapshot.needs,
                "costs": snapshot.costs,
                "tickets": snapshot.tickets,
                "statuses": snapshot.statuses,
                "runs": snapshot.runs,
                "intents": self._intent_rows(),
                "stages": snapshot.stages,
                "waitingRuns": snapshot.waits,
                "gates": snapshot.gates,
                "landing": self._landing or {"enabled": False, "target": "main", "items": []},
                "cases": views.cases(self._dir / "cases", self._runs, snapshot.states),
                "runLines": snapshot.lines,
                "warnings": briefing.mark(self._warning_rows(), self._intents),
                "loop": views.loop(self._dir / "loop" / "status.json"),
            }

    def _fold_into(self, snapshot: _Snapshot, fold: RunFold, holders: dict[str, str], now: float) -> None:
        by_run = self._warned.get("by_run")
        state = outcome.outcome(fold, self._state(fold, holders), self._runs.values(), self.task_states, self._saved())
        health = self._health(fold, state, now)
        ticket = self.tracker(fold.run) if self.tracker else None
        title = self._title(fold, ticket)
        snapshot.cards.append(self._card(fold, state, title, holders))
        cost: Row = {"run": fold.run, "spent": fold.total_usd}
        if fold.budget_usd is not None:
            cost["budgetUsd"] = fold.budget_usd
        snapshot.costs.append(cost)
        if (need := self._need(fold, state, health, title)) is not None:
            snapshot.needs.append(need)
        if state != "superseded":
            snapshot.questions.extend(self._questions(fold))
        snapshot.tickets[fold.run] = ticket or {
            "id": fold.run,
            "title": title,
            "status": state,
            "description": fold.task or "No description in the tracker yet.",
            "acceptance": [],
            **briefing.split_task(fold.task)[1],
        }
        if fold.gate is not None:
            snapshot.gates[fold.run] = fold.gate
        snapshot.statuses[fold.run] = fold.status() | {"state": state, "health": health}
        snapshot.statuses[fold.run]["harness"] = self._harness(fold)
        asks = bool(self._open(fold))
        snapshot.stages[fold.run], snapshot.states[fold.run] = views.stages(fold, state, now, asks=asks), state
        if not asks and (waiting := views.wait(fold, state, self._license(fold.run))) is not None:
            snapshot.waits.append(waiting)
        mine: list[object] = by_run.get(fold.run, []) if isinstance(by_run, dict) and not self._ended(fold.run) else []
        view = {"state": state, "health": health, "title": title, "asks": asks, "plan": self._license(fold.run)}
        view["live"] = not fold.result and state in {"running", "hold"}
        view["pool"] = (self.pool or self.repo.name) if fold.slot else ""
        view |= {
            "slot": snapshot.cards[-1].get("slot", ""),
            "warnings": [w.get("id") for w in mine if isinstance(w, dict)],
        }
        snapshot.lines.append(briefing.run_line(fold, view, self._runs.values(), now))
        snapshot.runs[fold.run] = {
            "state": state,
            "health": health,
            "node": fold.node,
            "attempt": fold.attempt,
            "workflow": fold.workflow,
            "interrupted": state == "failed" and not fold.result,
        }

    def _saved(self) -> Collection[str]:
        return {*(self.parked() if self.parked else ()), *views.parked_runs(self._dir / "loop" / "status.json")}

    def _spend(self) -> None:
        spent: dict[str, float] = {}
        for row in self._usage:
            if (run := text(row, "run")) and (cost := num(row, "cost_usd")) is not None:
                spent[run] = spent.get(run, 0.0) + cost
        for fold in self._runs.values():
            fold.ledger_usd = spent.get(fold.run, 0.0)

    def _card(self, fold: RunFold, state: str, title: str, holders: dict[str, str]) -> Row:
        at_gate = any(word in fold.node.lower() for word in _GATE_WORDS)
        lane = {"done": "done", "ready": "ready", "superseded": "old", "running": "gate" if at_gate else "run"}.get(state, "hold")
        card: Row = {"id": fold.run, "title": title, "lane": lane, "cost": fold.total_usd}
        if fold.slot and (holders.get(fold.slot) == fold.run or state != "done"):
            card["slot"], card["swim"] = fold.slot, fold.slot
        if fold.budget_usd is not None:
            card["budgetUsd"] = fold.budget_usd
        if failed := fold.failed_node or (fold.last_failed[0] if fold.last_failed and state == "failed" else ""):
            card["failedNode"] = failed
        return card

    def _need(self, fold: RunFold, state: str, health: str, title: str) -> Row | None:
        failed = state in {"failed", "stuck"}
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
            row["freeText"] = q.kind != GATE
            if q.context:
                row["context"] = q.context
            if q.effects:
                row["effects"] = dict(q.effects)
            if (intent := applied.get(q.id)) is not None:
                row["answer"] = text(intent, "value") or text(intent, "kind")
            out.append(row)
        return out

    def _floor(self, holders: dict[str, str], runs: dict[str, Row], tickets: dict[str, Row], now: float) -> list[Row]:
        return [self._slot_row(slot, holders.get(slot.name, ""), runs, tickets, now) for slot in self._slot_rows]

    def _slot_row(self, slot: SlotRow, run: str, runs: dict[str, Row], tickets: dict[str, Row], now: float) -> Row:
        row: Row = {"id": slot.name, "name": slot.name, "lane": "", "state": "free"}
        if slot.state == "blocked":
            listed = ", ".join(slot.files[:5]) or slot.why
            row |= {"state": "look", "idleWhy": f"leftovers from {slot.owner or 'an earlier run'}: {listed}", "problems": len(slot.files)}
            if slot.owner in tickets:
                row["ticket"] = {"id": slot.owner, "title": tickets[slot.owner]["title"]}
        elif slot.state == "broken":
            row |= {"state": "look", "idleWhy": f"retired: {slot.why or 'it failed its checks'}", "problems": 1}
        elif slot.state == "leased" and run:
            row |= self._held_row(run, runs[run], tickets, now)
        elif slot.state == "leased":
            row |= {"state": "running", "doing": "leased by a run this journal does not know"}
        else:
            row["idleWhy"] = "not set up yet" if slot.state == "unprepared" else "no ready work"
        return row

    def _held_row(self, run: str, view: Row, tickets: dict[str, Row], now: float) -> Row:
        fold = self._runs[run]
        row: Row = {
            "lane": self._license(run),
            "pool": self.pool or self.repo.name,
            "ticket": {"id": run, "title": tickets[run]["title"]},
            "since": fold.node_since or fold.slot_at or now,
        }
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
        return row

    def _harness(self, fold: RunFold) -> str:
        said = next((text(r, "harness") for r in reversed(self._usage) if r.get("run") == fold.run and text(r, "harness")), "")
        return fold.harness or said or "?"

    def _license(self, run: str) -> str:
        return views.license_of(self._usage, run)

    def _intent_rows(self) -> list[Row]:
        out: list[Row] = []
        for intent in self._intents:
            fold = self._runs.get(text(intent, "run"))
            state, note, _ = fold.acks.get(text(intent, "id"), ("pending", "", 0.0)) if fold else ("pending", "", 0.0)
            if text(intent, "kind").endswith("_warning"):
                state = "applied"
            out.append({**intent, "state": state, "note": note})
        return out

    def _warning_rows(self) -> list[Row]:
        found = self._warned.get("warnings")
        warnings: list[object] = found if isinstance(found, list) else []
        return [briefing.contract_warning(w) for w in warnings if isinstance(w, dict) and not self._ended(text(w, "run"))]

    def _ended(self, run: str) -> bool:
        fold = self._runs.get(run)
        return fold is not None and fold.result not in {"", "waiting"}

    def warning(self, warning_id: str) -> Row | None:
        with self._lock:
            return next((w for w in self._warning_rows() if w.get("id") == warning_id), None)

    def pending(self) -> list[Row]:
        with self._lock:
            return [i for i in self._intent_rows() if i["state"] == "pending"]

    def open_questions(self, run: str) -> dict[str, list[str]]:
        with self._lock:
            fold = self._runs.get(run)
            return {q: list(fold.questions[q].options) for q in self._open(fold)} if fold else {}

    def question_kind(self, run: str, question: str) -> str:
        with self._lock:
            fold = self._runs.get(run)
            return fold.questions[question].kind if fold and question in fold.questions else ""

    def digest(self, snapshot: Row) -> str:
        return json.dumps({k: v for k, v in snapshot.items() if k != "at"}, sort_keys=True, default=str)


def _grown(rows: list[Row], tail: JsonlTail) -> list[Row]:
    replaced, new = tail.poll()
    return new if replaced else [*rows, *new]
