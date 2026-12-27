"""One run folded from its event lines and journal entries into what the UI contract shows.

The token and command arithmetic follows ``RunFollow`` in ``ui/src/packages/contract`` line for line, so the board and the
single-run view agree. A figure no line reported stays ``None``: unknown is never drawn as zero.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from yosefactory.serve.sources import Row, num, text

if TYPE_CHECKING:
    from yosefactory.serve.sources import JournalRow

__all__ = ["SLOT_NODE", "Question", "RunFold", "StageFold"]

SLOT_NODE = "__slot__"
_FAILURES_KEPT = 50


@dataclass(slots=True)
class StageFold:
    """One node of the run across its attempts: what the stage stepper and a trial comparison show."""

    attempts: int = 0
    fails: int = 0
    skipped: bool = False
    ms: float = 0.0
    cost: float | None = None
    since: float | None = None  # set while an attempt is in flight
    last_ok: bool | None = None


@dataclass(slots=True)
class Question:
    """A question the runner asked the owner. It is answered only once the runner confirms an intent for it."""

    id: str
    prompt: str
    options: list[str]
    kind: str
    since: float


def _add(total: float | None, more: float | None) -> float | None:
    return total if more is None else (total or 0.0) + more


def _known(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def _unknown(*keys: str) -> dict[str, float | None]:
    return dict.fromkeys(keys)


@dataclass(slots=True)
class RunFold:
    run: str
    # the run record: what `yose run` was asked, and how the runner said it ended
    task: str = ""
    workflow: str = ""
    base: str = ""
    budget_usd: float | None = None
    result: str = ""  # done | failed | stuck | stopped, "" while the runner has not said
    failed_node: str = ""
    ended_at: float | None = None
    run_started_at: float | None = None  # the newest `run start`: a resume counts
    steps: list[str] = field(default_factory=list)  # the plan's node ids, in order
    stages: dict[str, StageFold] = field(default_factory=dict)
    wait: tuple[str, float | None] | None = None  # (node, until) while the run waits for quota or for the owner
    plan_name: str = ""
    plan_version: int | None = None
    plan_digest: str = ""
    plan_id: str = ""  # the workflow's version id, `<name>@<version>+<digest>`, when the runner wrote one
    uses: list[Row] = field(default_factory=list)  # one per attempt of a node, in order: the briefing's ``StageUse``
    waits: list[Row] = field(default_factory=list)  # {node, from, to?}: stretches the run spent ended as waiting
    went_back: int = 0
    # the journal
    slot: str = ""
    slot_at: float | None = None
    attempts: dict[str, int] = field(default_factory=dict)
    last_failed: tuple[str, float] | None = None  # (node, at) of the newest failed entry, cleared by a later pass
    # the event file
    started_at: float | None = None
    last_at: float | None = None
    model: str = ""
    cost_usd: float | None = None
    node: str = ""  # the node in flight
    attempt: int = 0
    node_since: float | None = None
    running: tuple[str, float] | None = None  # the command in flight and when it began
    commands: int = 0
    failed: int = 0
    failures: list[Row] = field(default_factory=list)
    recent: list[bool] = field(default_factory=list)
    tokens: dict[str, float | None] = field(default_factory=lambda: _unknown("input", "output", "cacheRead", "cacheCreate"))
    context: dict[str, float | None] = field(default_factory=lambda: _unknown("used", "max"))
    compactions: float | None = None
    questions: dict[str, Question] = field(default_factory=dict)
    acks: dict[str, tuple[str, str, float]] = field(default_factory=dict)  # intent id -> (applied | rejected, note, at)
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
        handler = _HANDLERS.get(text(line, "type"))
        if handler is not None:
            try:
                handler(self, line, at or 0.0)
            except (ValueError, TypeError, OverflowError):
                return  # one line with a value of the wrong kind is skipped; the lines after it still count

    def _seen(self, at: float) -> None:
        self.started_at = at if self.started_at is None else min(self.started_at, at)
        self.last_at = at if self.last_at is None else max(self.last_at, at)

    def _run(self, line: Row, at: float) -> None:
        if line.get("state") == "start":
            self.task, self.workflow = text(line, "task") or self.task, text(line, "workflow") or self.workflow
            self.base = text(line, "base") or self.base
            self.budget_usd = num(line, "budget_usd")
            self.result, self.failed_node, self.ended_at = "", "", None  # a resumed run is running again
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
                self.steps = [str(step) for step in steps]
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
        if state == "skipped":  # a step off the branch the run took: it never ran, so it is neither passed nor failed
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
            stage.attempts = max(0, stage.attempts - 1)  # the node could not start: no attempt was spent
            self.wait = (name, num(line, "until"))
            self.waits.append({"node": name, "from": at})
        else:
            stage.last_ok = line.get("ok") is not False
            stage.fails += 0 if stage.last_ok else 1

    def _agent(self, line: Row, _at: float) -> None:
        if line.get("type") == "start":
            self.model = text(line, "model") or self.model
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
        options = line.get("options")
        self.questions[qid] = Question(
            qid,
            text(line, "text"),
            [str(o) for o in options] if isinstance(options, list) else [],
            text(line, "kind") or "question",
            at,
        )

    def _intent(self, line: Row, at: float) -> None:
        if (iid := text(line, "id")) and (state := text(line, "state")) in ("applied", "rejected"):
            self.acks[iid] = (state, text(line, "note"), at)

    def status(self) -> Row:
        """The contract's ``RunStatus``."""
        started = self.started_at or 0.0
        out: Row = {
            "harness": "?",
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
            "costUsd": self.cost_usd,
            "compactions": self.compactions,
            "context": dict(self.context),
        }
        if self.running:
            out["running"] = {"text": self.running[0], "startedAt": self.running[1]}
        if self.budget_usd is not None:
            out["budgetUsd"] = self.budget_usd
        return out


_HANDLERS = {
    "run": RunFold._run,  # noqa: SLF001
    "node": RunFold._node,  # noqa: SLF001
    "start": RunFold._agent,  # noqa: SLF001
    "end": RunFold._agent,  # noqa: SLF001
    "tool": RunFold._tool,  # noqa: SLF001
    "tokens": RunFold._tokens,  # noqa: SLF001
    "question": RunFold._question,  # noqa: SLF001
    "intent": RunFold._intent,  # noqa: SLF001
}
