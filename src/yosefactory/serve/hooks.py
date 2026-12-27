"""What the runner calls so the server has something true to show: the run record, owner questions, and stop.

All of it is lines appended to the run's own event file (``.yose/events/<run>.jsonl``), next to the lines ``events.py`` writes:

- ``run``: ``state: start`` with ``task``, ``workflow``, ``base``, ``budget_usd``; ``state: end`` with ``result`` and ``failed_node``;
- ``question``: ``id``, ``text``, ``options``, ``kind`` (question | gate): the run waits for the owner;
- ``intent``: ``id``, ``state`` (applied | rejected), ``note``: the runner's word on an intent from the UI.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from yosefactory.serve.intents import Inbox, append_line

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from any_workflow import Node

    from yosefactory.runner import Context, Executor, Outcome

__all__ = ["RunRecord", "StoppedError", "stoppable"]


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

    def start(self, *, task: str, workflow: str, base: str, budget_usd: float | None) -> None:
        """Called when ``yose run`` starts or resumes the run. Running it again is the retry the owner asked for."""
        self._write("run", state="start", task=task, workflow=workflow, base=base, budget_usd=budget_usd)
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

    def ask(self, question: str, prompt: str, options: Sequence[str] = (), *, kind: str = "question") -> None:
        self._write("question", id=question, text=prompt, options=list(options), kind=kind)

    def answer(self, question: str) -> str | None:
        """The owner's answer to ``question`` (``approve`` for an approval), confirmed as it is taken; ``None`` while there is none."""
        for intent in self.inbox.pending(self.run):
            if intent.kind in ("answer", "approve") and intent.question == question:
                self.inbox.confirm(intent, at=self._clock())
                return intent.value or intent.kind
        return None

    def stop_requested(self) -> bool:
        """True once, when the owner asked to stop: the intent is confirmed here, and the caller must then stop."""
        asked = [i for i in self.inbox.pending(self.run) if i.kind == "stop"]
        for intent in asked:
            self.inbox.confirm(intent, note="stopped before the next node", at=self._clock())
        return bool(asked)


def stoppable(executors: Mapping[str, Executor], record: RunRecord) -> dict[str, Executor]:
    """The same executors, each checking for the owner's stop before it starts a node.

    A node already running is not interrupted: the stop takes effect before the next one. The run can be resumed with the same id.
    """

    def wrap(inner: Executor) -> Executor:
        def run(node: Node, ctx: Context) -> Outcome:
            if record.stop_requested():
                record.end("stopped", node.id)
                raise StoppedError(node.id)
            return inner(node, ctx)

        return run

    return {name: wrap(inner) for name, inner in executors.items()}
