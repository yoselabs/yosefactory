"""What the runner calls so the server has something true to show: the run record, owner questions, and stop.

All of it is lines appended to the run's own event file (``.yose/events/<run>.jsonl``), next to the lines ``events.py`` writes:

- ``run``: ``state: start`` with ``task``, ``workflow``, ``version``, ``base``, ``budget_usd``; ``state: end`` with ``result``
  and ``failed_node``;
- ``question``: ``id``, ``text``, ``options``, ``kind`` (question | gate): the run waits for the owner;
- ``intent``: ``id``, ``state`` (applied | rejected), ``note``: the runner's word on an intent from the UI.
"""

from __future__ import annotations

import threading
import time
from dataclasses import replace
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


class StoppedError(Exception):
    """The owner stopped the run. Raised between nodes, so the journal keeps every finished node and the slot is released."""


class RunRecord:
    """The run's own account of itself in its event file. ``clock`` is injectable for tests."""

    def __init__(self, repo: Path, run: str, *, clock: Callable[[], float] = time.time) -> None:
        self.run = run
        self.inbox = Inbox(repo)
        self._path = repo / ".yose" / "events" / f"{run}.jsonl"
        self._clock = clock

    def _write(self, type_: str, **fields: object) -> None:
        append_line(self._path, {"at": self._clock(), "type": type_, **fields})

    def start(
        self,
        *,
        task: str,
        workflow: str,
        base: str,
        budget_usd: float | None,
        steps: Sequence[str] = (),
        version: str = "",
        plan: Mapping[str, object] | None = None,
    ) -> None:
        """Called when ``yose run`` starts or resumes the run. Running it again is the retry the owner asked for.

        ``steps`` are the plan's node ids in order: what a view needs to draw the stages that have not run yet. ``version`` is the
        workflow's version id (name, version number and the digest of the file, its prompts and its scripts); ``plan`` is the
        workflow's own name, version and digest.
        """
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
            if intent.kind == "stop":  # it arrived during the last node: say so, so it does not wait forever
                self.inbox.confirm(intent, applied=False, note="the run ended first", at=self._clock())

    def ask(self, question: str, prompt: str, options: Sequence[str] = (), *, kind: str = "question", node: str = "") -> None:
        self._write("question", id=question, text=prompt, options=list(options), kind=kind, node=node)

    def answer(self, question: str) -> str | None:
        """The owner's answer to ``question`` (``approve`` for an approval), confirmed as it is taken; ``None`` while there is none."""
        for intent in self.inbox.pending(self.run):
            if intent.kind in ("answer", "approve") and intent.question == question:
                self.inbox.confirm(intent, at=self._clock())
                return intent.value or intent.kind
        return None

    def asked(self, node: str) -> dict[str, tuple[str, str | None]]:
        """The questions ``node`` has asked in this run, oldest first: id -> (the question, the confirmed answer or ``None``)."""
        _, lines = read_from(self._path, 0)
        intents = {i.id: i for i in self.inbox.all(self.run)}
        out: dict[str, tuple[str, str | None]] = {}
        for line in lines:
            qid = text(line, "id")
            if line.get("type") == "question" and line.get("node") == node:
                out[qid] = (text(line, "text"), None)
            elif line.get("type") == "intent" and line.get("state") == "applied":
                intent = intents.get(qid)
                if intent is not None and intent.question in out and intent.kind in ("answer", "approve"):
                    out[intent.question] = (out[intent.question][0], intent.value or intent.kind)
        return out

    def stop_requested(self, note: str = "stopped before the next node") -> bool:
        """True once, when the owner asked to stop: the intent is confirmed here, and the caller must then stop."""
        asked = [i for i in self.inbox.pending(self.run) if i.kind == "stop"]
        for intent in asked:
            self.inbox.confirm(intent, note=note, at=self._clock())
        return bool(asked)


def stoppable(executors: Mapping[str, Executor], record: RunRecord, *, poll_s: float = 1.0) -> dict[str, Executor]:
    """The same executors, each honouring the owner's stop: before it starts a node, and while the node runs.

    Mid-node, the processes the node started in its slot are killed (``writers.stop``: whole process groups, so nothing goes on
    writing), the attempt is not journaled, and the run ends as ``stopped``. Running it again with the same id resumes it.
    """

    owed = threading.Event()  # a stop that arrived as a node was finishing: its work is kept, the run stops before the next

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
                        if writers.stop(ctx.slot):  # again on every poll: a node may start its next process after the first kill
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


_ASK, _OPTIONS = "ASK-OWNER:", "OPTIONS:"
_RECHECK_S = 24 * 3600.0
ASK_HINT = (
    "If you cannot go on without a decision only the owner can make, end your reply with one line `ASK-OWNER: <the question>` "
    "and, when the answer is a choice, one line `OPTIONS: first | second`. Ask only then: the run stops until they answer."
)


def asking(executors: Mapping[str, Executor], record: RunRecord, *, clock: Callable[[], float] = time.time) -> dict[str, Executor]:
    """The same executors, able to ask the owner and wait without holding the run's process or its lease.

    A node whose output ends with ``ASK-OWNER: ...`` (and optionally ``OPTIONS: a | b``) is not journaled: the question goes to
    the run's event file and the node reports ``wait_until``, which ends the run as ``waiting`` and frees the lease. When the run
    is started again the node runs once more in the same slot, with every answer so far added to its feedback; while a question
    of the node is still open it does not run at all. The journal is untouched, so nothing else is repeated.
    """

    def wrap(inner: Executor) -> Executor:
        def run(node: Node, ctx: Context) -> Outcome:
            asked = record.asked(node.id)
            for qid in asked:
                record.answer(qid)  # take an answer that has arrived since
            asked = record.asked(node.id)
            if any(answer is None for _, answer in asked.values()):
                return Outcome(ok=False, output="waiting for the owner's answer", wait_until=clock() + _RECHECK_S)
            said = "".join(f"\nThe owner was asked: {prompt}\nThe owner answered: {answer}" for prompt, answer in asked.values())
            outcome = inner(node, replace(ctx, feedback=(ctx.feedback + said).strip()) if said else ctx)
            question, choices = _parse(outcome.output) if outcome.ok and outcome.wait_until is None else ("", [])
            if not question:
                return outcome
            record.ask(f"{node.id}#{len(asked) + 1}", question, choices, node=node.id)
            return Outcome(ok=False, output=outcome.output, wait_until=clock() + _RECHECK_S)

        return run

    return {name: wrap(inner) for name, inner in executors.items()}


def _parse(output: str) -> tuple[str, list[str]]:
    """The question a reply ends with, and its options. Only the closing lines count: a reply that quotes the marker is no question."""
    lines = [line.strip() for line in output.strip().splitlines() if line.strip()][-2:]
    choices: list[str] = []
    if lines and lines[-1].startswith(_OPTIONS):
        choices = [o.strip() for o in lines.pop()[len(_OPTIONS) :].split("|") if o.strip()]
    if lines and lines[-1].startswith(_ASK):
        return lines[-1][len(_ASK) :].strip(), choices
    return "", []
