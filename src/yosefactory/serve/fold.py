from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from yosefactory.serve.sources import Row, num, text

if TYPE_CHECKING:
    from yosefactory.serve.sources import JournalRow

__all__ = ["SLOT_NODE", "Question", "RunFold", "StageFold"]

SLOT_NODE = "__slot__"
_SAID_MAX = 300
_GATE_STEPS = 60
_GATE_SHORT = 80
_GATE_TEXT = 300
_GATE_TAIL = 4096
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp(value: str, limit: int) -> str:
    return _CONTROL.sub("", value)[:limit]


def _dicts(values: list[object]) -> list[Row]:
    out: list[Row] = []
    for value in values:
        if isinstance(value, dict):
            entry: Row = value
            out.append(entry)
    return out


def _gate_step(step: Row) -> Row:
    out: Row = {
        "step": _clamp(text(step, "step"), _GATE_SHORT),
        "state": _clamp(text(step, "state"), _GATE_SHORT),
        "lane": int(lane) if (lane := num(step, "lane")) is not None and lane >= 0 else 0,
    }
    for key in ("began", "ran", "ended", "seconds", "wait", "usualSec", "usualRuns"):
        if (value := num(step, key)) is not None:
            out[key] = value
    if step.get("slow") is True:
        out["slow"] = True
    if text(step, "why"):
        out["why"] = _clamp(text(step, "why"), _GATE_TEXT)
    if text(step, "tail"):
        out["tail"] = _clamp(text(step, "tail"), _GATE_TAIL)
    return out


_FAILURES_KEPT = 50


@dataclass(slots=True)
class StageFold:
    attempts: int = 0
    fails: int = 0
    skipped: bool = False
    ms: float = 0.0
    cost: float | None = None
    since: float | None = None
    last_ok: bool | None = None


@dataclass(slots=True)
class Question:
    id: str
    prompt: str
    options: list[str]
    kind: str
    since: float
    context: str = ""
    effects: dict[str, str] = field(default_factory=dict)


def _add(total: float | None, more: float | None) -> float | None:
    return total if more is None else (total or 0.0) + more


def _known(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def _unknown(*keys: str) -> dict[str, float | None]:
    return dict.fromkeys(keys)


@dataclass(slots=True)
class RunFold:
    run: str
    task: str = ""
    workflow: str = ""
    base: str = ""
    budget_usd: float | None = None
    result: str = ""
    failed_node: str = ""
    ended_at: float | None = None
    run_started_at: float | None = None
    steps: list[str] = field(default_factory=list)
    stages: dict[str, StageFold] = field(default_factory=dict)
    wait: tuple[str, float | None] | None = None
    plan_name: str = ""
    plan_version: int | None = None
    plan_digest: str = ""
    plan_id: str = ""
    uses: list[Row] = field(default_factory=list)
    waits: list[Row] = field(default_factory=list)
    went_back: int = 0
    slot: str = ""
    slot_at: float | None = None
    attempts: dict[str, int] = field(default_factory=dict)
    last_failed: tuple[str, float] | None = None
    started_at: float | None = None
    last_at: float | None = None
    model: str = ""
    harness: str = ""
    cost_usd: float | None = None
    ledger_usd: float = 0.0
    node: str = ""
    attempt: int = 0
    node_since: float | None = None
    running: tuple[str, float] | None = None
    commands: int = 0
    failed: int = 0
    failures: list[Row] = field(default_factory=list)
    recent: list[bool] = field(default_factory=list)
    tokens: dict[str, float | None] = field(default_factory=lambda: _unknown("input", "output", "cacheRead", "cacheCreate"))
    context: dict[str, float | None] = field(default_factory=lambda: _unknown("used", "max"))
    compactions: float | None = None
    questions: dict[str, Question] = field(default_factory=dict)
    said: tuple[str, float] | None = None
    gate: Row | None = None
    wait_plans: list[str] = field(default_factory=list)
    acks: dict[str, tuple[str, str, float]] = field(default_factory=dict)
    _counted: set[str] = field(default_factory=set)

    def journal(self, row: JournalRow) -> None:
        self._seen(row.at)
        if row.stage == SLOT_NODE:
            self.slot, self.slot_at = row.value, row.at
            return
        self.attempts[row.stage] = self.attempts.get(row.stage, 0) + 1
        self.last_failed = None if '"ok": true' in row.value[:16] else (row.stage, row.at)

    def event(self, line: Row) -> None:
        at = num(line, "at")
        if at is not None:
            self._seen(at)
        handler = {
            "run": self._run,
            "node": self._node,
            "start": self._agent,
            "end": self._agent,
            "tool": self._tool,
            "tokens": self._tokens,
            "question": self._question,
            "assistant": self._said,
            "gate": self._gate,
            "intent": self._intent,
        }.get(text(line, "type"))
        if handler is not None:
            try:
                handler(line, at or 0.0)
            except (ValueError, TypeError, OverflowError):
                return

    def _seen(self, at: float) -> None:
        self.started_at = at if self.started_at is None else min(self.started_at, at)
        self.last_at = at if self.last_at is None else max(self.last_at, at)

    @property
    def total_usd(self) -> float | None:
        known = max(self.ledger_usd, self.cost_usd or 0.0)
        return known if known > 0 or self.cost_usd is not None else None

    def _run(self, line: Row, at: float) -> None:
        if line.get("state") == "start":
            self.task, self.workflow = text(line, "task") or self.task, text(line, "workflow") or self.workflow
            self.base = text(line, "base") or self.base
            self.budget_usd = num(line, "budget_usd")
            self.result, self.failed_node, self.ended_at = "", "", None
            self.run_started_at, self.wait = at, None
            if self.waits and "to" not in self.waits[-1]:
                self.waits[-1]["to"] = at
            self.plan_id = text(line, "version") or self.plan_id
            plan = line.get("plan")
            if isinstance(plan, dict):
                self.plan_name = str(plan.get("name") or self.plan_name)
                self.plan_digest = str(plan.get("digest") or self.plan_digest)
                version = plan.get("version")
                self.plan_version = version if isinstance(version, int) else self.plan_version
            steps = line.get("steps")
            if isinstance(steps, list) and steps:
                recorded_steps: list[object] = steps
                self.steps = [str(step) for step in recorded_steps]
        else:
            self.result, self.failed_node, self.ended_at = text(line, "result") or "failed", text(line, "failed_node"), at
            self.node, self.running = "", None

    def _node(self, line: Row, at: float) -> None:
        name, state = text(line, "node"), line.get("state")
        stage = self.stages.setdefault(name, StageFold())
        if state == "start":
            self.node, self.attempt, self.node_since = name, int(num(line, "attempt") or 0), at
            stage.attempts, stage.since, self.wait = stage.attempts + 1, at, None
            if self.uses and self.steps.count(name) and self.steps.count(str(self.uses[-1]["stage"])):
                self.went_back += self.steps.index(name) < self.steps.index(str(self.uses[-1]["stage"]))
            started: Row = {"stage": name, "attempt": self.attempt, "state": "running", "from": at}
            self.uses.append({**started, "activeSec": None, "freshTokens": None, "costUsd": None})
            return
        if state == "skipped":
            stage.skipped = True
            self.uses.append(
                {
                    "stage": name,
                    "attempt": 0,
                    "state": "skipped",
                    "from": at,
                    "to": at,
                    "activeSec": None,
                    "freshTokens": None,
                    "costUsd": None,
                }
            )
            return
        self.node, self.running = "", None
        if stage.since is not None:
            stage.ms, stage.since = stage.ms + (at - stage.since) * 1000, None
        if self.uses and self.uses[-1]["stage"] == name and "to" not in self.uses[-1]:
            use, began = self.uses[-1], self.uses[-1]["from"]
            use |= {"to": at, "activeSec": at - began if isinstance(began, float) else None}
            use["state"] = "skipped" if state == "waiting" else "failed" if line.get("ok") is False else "ok"
        if state == "waiting":
            stage.attempts = max(0, stage.attempts - 1)
            self.wait = (name, num(line, "until"))
            plans = line.get("plans")
            listed: list[object] = plans if isinstance(plans, list) else []
            self.wait_plans = [str(p) for p in listed]
            self.waits.append({"node": name, "from": at})
        else:
            stage.last_ok = line.get("ok") is not False
            stage.fails += 0 if stage.last_ok else 1

    def _agent(self, line: Row, _at: float) -> None:
        if line.get("type") == "start":
            self.model = text(line, "model") or self.model
            self.harness = text(line, "harness") or self.harness
            return
        self.running = None
        self.cost_usd = _add(self.cost_usd, num(line, "cost_usd"))
        if name := text(line, "node"):
            stage = self.stages.setdefault(name, StageFold())
            stage.cost = _add(stage.cost, num(line, "cost_usd"))
            if self.uses and self.uses[-1]["stage"] == name:
                self.uses[-1]["costUsd"] = _add(_known(self.uses[-1]["costUsd"]), num(line, "cost_usd"))

    def _tool(self, line: Row, at: float) -> None:
        what = text(line, "text")
        key = text(line, "id") or f"{text(line, 'node')}:{line.get('attempt')}:{what}"
        if key not in self._counted:
            self._counted.add(key)
            self.commands += 1
        if not line.get("done"):
            self.running = (what, at)
            return
        if self.running and self.running[0] == what:
            self.running = None
        ok = line.get("ok") is not False
        self.recent = [*self.recent[-4:], ok]
        if not ok:
            self.failed += 1
            failure: Row = {"text": what, "at": at}
            if (code := num(line, "exit")) is not None:
                failure["exit"] = int(code)
            self.failures = [*self.failures[-(_FAILURES_KEPT - 1) :], failure]

    def _tokens(self, line: Row, _at: float) -> None:
        cached, written, total = num(line, "cached"), num(line, "cache_write"), num(line, "input")
        fresh = None if total is None else max(0.0, total - (cached or 0.0) - (written or 0.0))
        self.tokens = {
            "input": _add(self.tokens["input"], fresh),
            "output": _add(self.tokens["output"], num(line, "output")),
            "cacheRead": _add(self.tokens["cacheRead"], cached),
            "cacheCreate": _add(self.tokens["cacheCreate"], written),
        }
        if self.uses and "to" not in self.uses[-1]:
            self.uses[-1]["freshTokens"] = _add(_known(self.uses[-1]["freshTokens"]), fresh)
        if (used := num(line, "context")) is not None:
            self.context["used"] = used
        if (window := num(line, "window")) is not None:
            self.context["max"] = window
        if (count := num(line, "compactions")) is not None:
            self.compactions = count

    def _question(self, line: Row, at: float) -> None:
        if not (qid := text(line, "id")):
            return
        options, effects = line.get("options"), line.get("effects")
        choices: list[object] = options if isinstance(options, list) else []
        leads: dict[object, object] = effects if isinstance(effects, dict) else {}
        self.questions[qid] = Question(
            qid,
            text(line, "text"),
            [str(o) for o in choices],
            text(line, "kind") or "question",
            at,
            text(line, "context"),
            {str(k): str(v) for k, v in leads.items()},
        )

    def _gate(self, line: Row, at: float) -> None:
        steps = line.get("steps")
        rows: list[object] = steps if isinstance(steps, list) else []
        self.gate = {
            "node": _clamp(text(line, "node"), _GATE_SHORT),
            "attempt": int(num(line, "attempt") or 0),
            "done": line.get("done") is True,
            "at": at,
            "steps": [_gate_step(step) for step in _dicts(rows[:_GATE_STEPS])],
        }
        queue = line.get("queue")
        if isinstance(queue, dict):
            holder = queue.get("holder")
            who: Row = {"who": _clamp(text(holder, "who"), _GATE_SHORT)} if isinstance(holder, dict) else {}
            if isinstance(holder, dict) and (held_since := num(holder, "since")) is not None:
                who["since"] = held_since
            self.gate["queue"] = {
                "state": _clamp(text(queue, "state"), _GATE_SHORT),
                "for": _clamp(text(queue, "for"), _GATE_TEXT),
                "since": num(queue, "since"),
                "holder": who,
            }
        for key in ("label", "verdict"):
            if text(line, key):
                self.gate[key] = _clamp(text(line, key), _GATE_TEXT)

    def _said(self, line: Row, at: float) -> None:
        said = " ".join(text(line, "text").split())
        if said:
            self.said = (said[:_SAID_MAX], at)

    def _intent(self, line: Row, at: float) -> None:
        if (iid := text(line, "id")) and (state := text(line, "state")) in {"applied", "rejected"}:
            self.acks[iid] = (state, text(line, "note"), at)

    def status(self) -> Row:
        started = self.started_at or 0.0
        out: Row = {
            "harness": self.harness or "?",
            "model": self.model or "?",
            "startedAt": started,
            "lastEventAt": self.last_at or started,
            "turns": {"last": None, "median": None},
            "tokens": dict(self.tokens),
            "commands": {
                "total": self.commands,
                "failed": self.failed,
                "recentFailed": sum(1 for ok in self.recent if not ok),
                "failures": list(self.failures),
            },
            "costUsd": self.total_usd,
            "latestUsd": self.cost_usd,
            "compactions": self.compactions,
            "context": dict(self.context),
        }
        if self.running:
            out["running"] = {"text": self.running[0], "startedAt": self.running[1]}
        if self.budget_usd is not None:
            out["budgetUsd"] = self.budget_usd
        return out
