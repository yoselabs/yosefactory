from __future__ import annotations

import threading
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from yosefactory import writers
from yosefactory.runner import Outcome
from yosefactory.serve.intents import Inbox, append_line
from yosefactory.serve.sources import read_from, text

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from any_workflow import Node

    from yosefactory.runner import Context, Executor

__all__ = ["ASK_HINT", "RunRecord", "StoppedError", "asking", "stoppable"]


@dataclass(frozen=True, slots=True, kw_only=True)
class StartOptions:
    task: str
    workflow: str
    base: str
    budget_usd: float | None
    steps: Sequence[str] = ()
    version: str = ""
    plan: Mapping[str, object] | None = None


@dataclass(frozen=True, slots=True)
class Question:
    prompt: str
    options: Sequence[str] = ()
    kind: str = "question"
    node: str = ""
    context: str = ""
    effects: Mapping[str, str] | None = None


class StoppedError(Exception):
    pass


class RunRecord:
    def __init__(self, repo: Path, run: str, *, clock: Callable[[], float] = time.time) -> None:
        self.run = run
        self.inbox = Inbox(repo)
        self._path = repo / ".yose" / "events" / f"{run}.jsonl"
        self._clock = clock

    def _write(self, type_: str, **fields: object) -> None:
        append_line(self._path, {"at": self._clock(), "type": type_, **fields})

    def start(self, options: StartOptions) -> None:
        task = options.task
        workflow = options.workflow
        base = options.base
        budget_usd = options.budget_usd
        steps = options.steps
        version = options.version
        plan = options.plan
        self._write(
            "run",
            state="start",
            task=task,
            workflow=workflow,
            base=base,
            budget_usd=budget_usd,
            steps=list(steps),
            version=version,
            plan=dict(plan or {}),
        )
        for intent in self.inbox.pending(self.run):
            if intent.kind == "retry":
                self.inbox.confirm(intent, note="run started again", at=self._clock())
            elif intent.kind == "stop":
                self.inbox.confirm(intent, applied=False, note="the run had already ended", at=self._clock())

    def end(self, result: str, failed_node: str = "") -> None:
        self._write("run", state="end", result=result, failed_node=failed_node)
        for intent in self.inbox.pending(self.run):
            if intent.kind == "stop":
                self.inbox.confirm(intent, applied=False, note="the run ended first", at=self._clock())

    def ask(self, question: str, prompt: str, options: Sequence[str] = (), *, kind: str = "question", node: str = "") -> None:
        self.put(question, Question(prompt, tuple(options), kind=kind, node=node))

    def put(self, question: str, asked: Question) -> None:
        extra: dict[str, object] = {}
        if asked.context:
            extra["context"] = asked.context
        if asked.effects:
            extra["effects"] = dict(asked.effects)
        self._write("question", id=question, text=asked.prompt, options=list(asked.options), kind=asked.kind, node=asked.node, **extra)

    def answer(self, question: str) -> str | None:
        for intent in self.inbox.pending(self.run):
            if intent.kind in {"answer", "approve"} and intent.question == question:
                self.inbox.confirm(intent, at=self._clock())
                return intent.value or intent.kind
        return None

    def approved(self, question: str) -> bool | None:
        """Tell whether the owner approved: True for an explicit approval, False for any other answer, None while open."""
        _, lines = read_from(self._path, 0)
        intents = {i.id: i for i in self.inbox.all(self.run)}
        out: bool | None = None
        for line in lines:
            intent = intents.get(text(line, "id")) if line.get("type") == "intent" and line.get("state") == "applied" else None
            if intent is not None and intent.question == question and intent.kind in {"answer", "approve"}:
                out = intent.kind == "approve"
        return out

    def asked(self, node: str) -> dict[str, tuple[str, str | None]]:
        _, lines = read_from(self._path, 0)
        intents = {i.id: i for i in self.inbox.all(self.run)}
        out: dict[str, tuple[str, str | None]] = {}
        for line in lines:
            qid = text(line, "id")
            if line.get("type") == "question" and line.get("node") == node:
                out[qid] = (text(line, "text"), None)
            elif line.get("type") == "intent" and line.get("state") == "applied":
                intent = intents.get(qid)
                if intent is not None and intent.question in out and intent.kind in {"answer", "approve"}:
                    out[intent.question] = (out[intent.question][0], intent.value or intent.kind)
        return out

    def stop_requested(self, note: str = "stopped before the next node") -> bool:
        asked = [i for i in self.inbox.pending(self.run) if i.kind == "stop"]
        for intent in asked:
            self.inbox.confirm(intent, note=note, at=self._clock())
        return bool(asked)


def stoppable(executors: Mapping[str, Executor], record: RunRecord, *, poll_s: float = 1.0) -> dict[str, Executor]:

    owed = threading.Event()

    def wrap(inner: Executor) -> Executor:
        def run(node: Node, ctx: Context) -> Outcome:
            if owed.is_set() or record.stop_requested():
                record.end("stopped", node.id)
                raise StoppedError(node.id)
            done, killed = threading.Event(), threading.Event()

            def watch() -> None:
                while not done.wait(poll_s):
                    if owed.is_set() or record.stop_requested("stopped while the node ran"):
                        owed.set()
                        if writers.stop(ctx.slot):
                            killed.set()

            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
            try:
                outcome = inner(node, ctx)
            finally:
                done.set()
                watcher.join()
            if killed.is_set():
                record.end("stopped", node.id)
                raise StoppedError(node.id)
            return outcome

        return run

    return {name: wrap(inner) for name, inner in executors.items()}


_ASK, _OPTIONS, _CONTEXT, _LEADS = "ASK-OWNER:", "OPTIONS:", "CONTEXT:", "=>"
_RECHECK_S = 24 * 3600.0
ASK_HINT = (
    "If you cannot go on without a decision only the owner can make, end your reply with one line `ASK-OWNER: <the question>`, "
    "one line `CONTEXT: <what the owner needs to know to decide, in a sentence or two>` and, when the answer is a choice, one line "
    "`OPTIONS: first => what happens if chosen | second => what happens if chosen`. Ask only then: the run stops until they answer."
)


def asking(executors: Mapping[str, Executor], record: RunRecord, *, clock: Callable[[], float] = time.time) -> dict[str, Executor]:

    def wrap(inner: Executor) -> Executor:
        def run(node: Node, ctx: Context) -> Outcome:
            asked = record.asked(node.id)
            for qid in asked:
                record.answer(qid)
            asked = record.asked(node.id)
            if any(answer is None for _, answer in asked.values()):
                return Outcome(ok=False, output="waiting for the owner's answer", wait_until=clock() + _RECHECK_S)
            said = "".join(f"\nThe owner was asked: {prompt}\nThe owner answered: {answer}" for prompt, answer in asked.values())
            outcome = inner(node, replace(ctx, feedback=(ctx.feedback + said).strip()) if said else ctx)
            asked_now = _parse(outcome.output) if outcome.ok and outcome.wait_until is None else None
            if asked_now is None:
                return outcome
            question, choices, context, effects = asked_now
            record.put(f"{node.id}#{len(asked) + 1}", Question(question, choices, node=node.id, context=context, effects=effects))
            return Outcome(ok=False, output=outcome.output, wait_until=clock() + _RECHECK_S)

        return run

    return {name: wrap(inner) for name, inner in executors.items()}


def _parse(output: str) -> tuple[str, list[str], str, dict[str, str]] | None:
    lines = [line.strip() for line in output.strip().splitlines() if line.strip()][-3:]
    choices: list[str] = []
    effects: dict[str, str] = {}
    context = ""
    while lines and lines[-1].startswith((_OPTIONS, _CONTEXT)):
        line = lines.pop()
        if line.startswith(_CONTEXT):
            context = line[len(_CONTEXT) :].strip()
            continue
        for raw in line[len(_OPTIONS) :].split("|"):
            label, _, effect = raw.partition(_LEADS)
            if label.strip():
                choices.append(label.strip())
                if effect.strip():
                    effects[label.strip()] = effect.strip()
    question = lines[-1][len(_ASK) :].strip() if lines and lines[-1].startswith(_ASK) else ""
    return (question, choices, context, effects) if question else None
