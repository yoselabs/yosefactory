"""Intents: what the owner asked for through the UI, on its way to the runner.

The server never acts on a run. It appends one line per intent to ``.yose/intents.jsonl``; the runner (see ``hooks.py``) reads the
lines for its run and confirms each with an ``intent`` line in the run's event file. Until that line exists the intent is
*pending* and the read model shows the question open, the run running: the UI cannot make something true by saying it.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from yosefactory.serve.sources import RUN_ID, Row, read_from, text

if TYPE_CHECKING:
    from pathlib import Path

    from yosefactory.serve.model import ReadModel

__all__ = ["KINDS", "Inbox", "Intent", "IntentError", "append_line"]

_SUBMIT = threading.RLock()  # one check-then-append at a time in this process: two clicks at once are one intent

KINDS = ("answer", "approve", "stop", "retry")
WARNING_KINDS = ("dismiss_warning", "confirm_warning")
_VALUE_MAX = 4000


class IntentError(Exception):
    """The intent was refused and nothing was written; ``status`` is the HTTP status that says why."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True, slots=True)
class Intent:
    id: str
    at: float
    run: str
    kind: str  # answer | approve | stop | retry
    question: str = ""
    value: str = ""


def append_line(path: Path, row: Row) -> None:
    """One whole line in one ``write`` on an append-mode descriptor: concurrent writers never interleave within a line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


class Inbox:
    """The intent log of one repository."""

    def __init__(self, repo: Path) -> None:
        self.path = repo / ".yose" / "intents.jsonl"
        self._events = repo / ".yose" / "events"

    def submit(self, body: Row, model: ReadModel) -> tuple[Intent, bool]:
        """Check ``body`` against the read model and record it. Returns the intent and whether it is new.

        The same ask while an earlier one is still pending returns the earlier one: a double click is one intent.
        """
        run, kind, question, value = text(body, "run"), text(body, "kind"), text(body, "question"), text(body, "value")
        if kind in WARNING_KINDS:
            return self._warning(body, model)
        if kind not in KINDS:
            raise IntentError(400, f"kind must be one of {', '.join(KINDS + WARNING_KINDS)}")
        if len(value) > _VALUE_MAX:
            raise IntentError(413, "value is too long")
        with _SUBMIT:
            model.refresh()  # judge the ask against the files as they are now, not as of the last tick
            if not RUN_ID.fullmatch(run) or not model.has(run):
                raise IntentError(404, "no such run")
            self._check(model, run, kind, question, value)
            for row in model.pending():
                if (row.get("run"), row.get("kind"), row.get("question")) == (run, kind, question):
                    if kind == "answer" and row.get("value") != value:
                        raise IntentError(409, "another answer to that question is waiting for the runner")
                    return _intent(row), False
            intent = Intent(secrets.token_hex(8), time.time(), run, kind, question, value if kind == "answer" else "")
            append_line(self.path, dict(asdict(intent)))
            return intent, True

    def _warning(self, body: Row, model: ReadModel) -> tuple[Intent, bool]:
        """The owner's word on a warning: ``dismiss_warning {id}`` (it is expected) or ``confirm_warning {id, action}`` (it is real).

        Confirming with ``stop`` or ``retry`` also records that intent for the warning's run, checked like any other; the warning
        itself changes only when the detector stops reporting it. Other actions have no carrier here yet and are refused.
        """
        kind, warning_id, action = text(body, "kind"), text(body, "id"), text(body, "action")
        with _SUBMIT:
            model.refresh()
            warning = model.warning(warning_id)
            if warning is None:
                raise IntentError(404, "no such warning")
            run = text(warning, "run")
            if kind == "confirm_warning":
                if action not in ("stop", "retry"):
                    raise IntentError(400, "action must be stop or retry")
                self.submit({"run": run, "kind": action}, model)
            intent = Intent(secrets.token_hex(8), time.time(), run, kind, warning_id, action if kind == "confirm_warning" else "")
            append_line(self.path, dict(asdict(intent)))
            return intent, True

    @staticmethod
    def _check(model: ReadModel, run: str, kind: str, question: str, value: str) -> None:
        if kind in ("answer", "approve"):
            options = model.open_questions(run).get(question)
            if options is None:
                raise IntentError(409, "that question is not open")
            if kind == "answer" and (not value or (options and value not in options)):
                raise IntentError(400, "value must be one of the question's options" if options else "value is required")
        elif question:
            raise IntentError(400, f"{kind} takes no question")
        elif kind == "stop" and not model.live(run):
            raise IntentError(409, "the run is not running")
        elif kind == "retry" and model.live(run):
            raise IntentError(409, "the run is still running")

    # ---- the runner's side ----

    def pending(self, run: str) -> list[Intent]:
        """Intents for ``run`` that its event file does not confirm yet, oldest first. Read from the files, every time."""
        _, lines = read_from(self._events / f"{run}.jsonl", 0)
        done = {text(line, "id") for line in lines if line.get("type") == "intent"}
        _, rows = read_from(self.path, 0)
        return [_intent(row) for row in rows if row.get("run") == run and text(row, "id") not in done]

    def all(self, run: str) -> list[Intent]:
        """Every intent ever recorded for ``run``, confirmed or not."""
        _, rows = read_from(self.path, 0)
        return [_intent(row) for row in rows if row.get("run") == run]

    def confirm(self, intent: Intent, *, applied: bool = True, note: str = "", at: float | None = None) -> None:
        """The runner's word on an intent, written to the run's event file: from here the read model shows it as fact."""
        append_line(
            self._events / f"{intent.run}.jsonl",
            {
                "at": time.time() if at is None else at,
                "type": "intent",
                "id": intent.id,
                "kind": intent.kind,
                "state": "applied" if applied else "rejected",
                "note": note,
            },
        )


def _intent(row: Row) -> Intent:
    at = row.get("at")
    return Intent(
        text(row, "id"),
        float(at) if isinstance(at, (int, float)) else 0.0,
        text(row, "run"),
        text(row, "kind"),
        text(row, "question"),
        text(row, "value"),
    )
