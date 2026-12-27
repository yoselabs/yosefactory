"""The tracker shape the loop is written against, and a local stand-in that keeps tickets in one file.

``Held``, ``Claim``, ``TrackerError`` and ``Dispatch`` mirror shelf any-tracker's dispatch protocol (shelf PR 636) name for name, so
the real package replaces them by changing an import once it is tagged. ``Tickets`` adds the two calls the loop needs beyond
dispatch: the text of a ticket and a note on it (any-tracker: ``history(held)[-1]`` and ``comment(held, text)``).

``LocalTracker`` is the stand-in: tickets in ``<repo>/.yose/tickets.json``, every call under a file lock and every write an atomic
replace, so several processes (the loop, a person adding a ticket) can use it and a kill leaves a whole file. A claim is a lease:
it lapses ``lease_s`` after its last renew, and a lapsed one can be claimed by another holder.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence
    from pathlib import Path

__all__ = ["Claim", "Dispatch", "ErrorKind", "Held", "LocalTracker", "StaleError", "Tickets", "TrackerError"]

ErrorKind = Literal["stale", "key_held", "failed"]

type _Task = dict[str, object]


class TrackerError(Exception):
    kind: ErrorKind = "failed"

    def __init__(self, text: str) -> None:
        super().__init__(f"{self.kind}: {text}")
        self.text = text


class StaleError(TrackerError):
    kind: ErrorKind = "stale"


@dataclass(frozen=True)
class Held:
    id: str
    key: str
    fingerprint: str
    closed: bool = False
    touched: bool = False
    version: str = ""
    close_reason: str = ""


@dataclass(frozen=True)
class Claim:
    id: str
    holder: str


class Dispatch(Protocol):
    def ready(self, label: str, /) -> Sequence[Held]: ...

    def claim(self, task: Held, holder: str, /) -> Claim: ...

    def renew(self, claim: Claim, /) -> None: ...

    def release(self, claim: Claim, /) -> None: ...

    def close_claimed(self, claim: Claim, reason: str, /) -> Held: ...


class Tickets(Dispatch, Protocol):
    def text(self, task_id: str, /) -> str: ...

    def note(self, task_id: str, text: str, /) -> None: ...


def _fingerprint(title: str, body: str, acceptance: str) -> str:
    parts = [part.replace("\r\n", "\n").strip() for part in (title, body, acceptance)]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]


class LocalTracker:
    """Tickets in one JSON file. ``add`` and ``tasks`` are for people and tests; the rest is :class:`Tickets`."""

    def __init__(self, path: Path, *, lease_s: float = 900.0, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self._lease_s = lease_s
        self._clock = clock

    @contextmanager
    def _open(self, *, write: bool) -> Generator[dict[str, _Task]]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                tasks = self._read()
            except (OSError, ValueError, TypeError) as error:
                message = f"{self.path} could not be read: {error}"
                raise TrackerError(message) from error
            yield tasks
            if write:
                tmp = self.path.with_suffix(".tmp")
                with tmp.open("w", encoding="utf-8") as out:
                    json.dump(tasks, out, indent=1, sort_keys=True)
                    out.flush()
                    os.fsync(out.fileno())
                tmp.replace(self.path)

    def _read(self) -> dict[str, _Task]:
        if not self.path.exists():
            return {}
        raw: object = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            message = "not an object"
            raise TypeError(message)
        return {str(k): v for k, v in raw.items() if isinstance(v, dict)}

    def _held(self, task_id: str, t: _Task) -> Held:
        holder = self._holder(t)
        status = "closed" if t.get("closed") else "in_progress" if holder else "open"
        return Held(
            task_id,
            str(t.get("key", task_id)),
            _fingerprint(str(t.get("title", "")), str(t.get("body", "")), str(t.get("acceptance", ""))),
            closed=bool(t.get("closed")),
            touched=bool(holder) or bool(t.get("notes")),
            version=json.dumps([status, holder]),
            close_reason=str(t.get("reason", "")),
        )

    def _holder(self, t: _Task) -> str:
        """Who holds the task now; a lapsed lease holds nothing."""
        expires = t.get("expires")
        live = isinstance(expires, (int, float)) and expires > self._clock()
        return str(t.get("holder", "")) if live else ""

    def _mine(self, tasks: dict[str, _Task], claim: Claim) -> _Task:
        t = tasks.get(claim.id)
        # A lapsed lease nobody took is still its holder's (any-tracker's rule), so the stored holder decides, not the expiry.
        if t is None or t.get("closed") or t.get("holder") != claim.holder:
            message = f"{claim.id} is no longer held by {claim.holder}"
            raise StaleError(message)
        return t

    def add(self, title: str, body: str = "", *, acceptance: str = "", labels: tuple[str, ...] = ("factory",), key: str = "") -> str:
        with self._open(write=True) as tasks:
            task_id = f"t-{len(tasks) + 1}"
            tasks[task_id] = {"key": key or task_id, "title": title, "body": body, "acceptance": acceptance, "labels": list(labels)}
            return task_id

    def edit(self, task_id: str, *, title: str | None = None, body: str | None = None) -> None:
        with self._open(write=True) as tasks:
            for name, value in (("title", title), ("body", body)):
                if value is not None:
                    tasks[task_id][name] = value

    def reopen(self, task_id: str) -> None:
        with self._open(write=True) as tasks:
            tasks[task_id].update(closed=False, reason="", holder="", expires=0)

    def tasks(self, label: str) -> list[Held]:
        with self._open(write=False) as tasks:
            return [self._held(i, t) for i, t in tasks.items() if label in _labels(t)]

    def notes(self, task_id: str) -> list[str]:
        with self._open(write=False) as tasks:
            notes = tasks[task_id].get("notes")
            return [str(n) for n in notes] if isinstance(notes, list) else []

    def ready(self, label: str, /) -> Sequence[Held]:
        with self._open(write=False) as tasks:
            return [self._held(i, t) for i, t in tasks.items() if label in _labels(t) and not t.get("closed") and not self._holder(t)]

    def claim(self, task: Held, holder: str, /) -> Claim:
        with self._open(write=True) as tasks:
            t = tasks.get(task.id)
            if t is None or t.get("closed") or self._holder(t):
                message = f"{task.id} is not free to claim"
                raise StaleError(message)
            t["holder"], t["expires"] = holder, self._clock() + self._lease_s
            return Claim(task.id, holder)

    def renew(self, claim: Claim, /) -> None:
        with self._open(write=True) as tasks:
            self._mine(tasks, claim)["expires"] = self._clock() + self._lease_s

    def release(self, claim: Claim, /) -> None:
        with self._open(write=True) as tasks:
            t = self._mine(tasks, claim)
            t["holder"], t["expires"] = "", 0

    def close_claimed(self, claim: Claim, reason: str, /) -> Held:
        with self._open(write=True) as tasks:
            t = self._mine(tasks, claim)
            t["closed"], t["reason"] = True, reason
            return self._held(claim.id, t)

    def text(self, task_id: str, /) -> str:
        with self._open(write=False) as tasks:
            t = tasks.get(task_id)
            if t is None:
                message = f"no ticket {task_id}"
                raise TrackerError(message)
            parts = [str(t.get("title", "")), str(t.get("body", ""))]
            if t.get("acceptance"):
                parts.append(f"Acceptance: {t['acceptance']}")
            return "\n\n".join(p for p in parts if p.strip())

    def note(self, task_id: str, text: str, /) -> None:
        with self._open(write=True) as tasks:
            t = tasks.get(task_id)
            if t is None:
                message = f"no ticket {task_id}"
                raise TrackerError(message)
            notes = t.get("notes")
            t["notes"] = [*(notes if isinstance(notes, list) else []), text]


def _labels(t: _Task) -> list[object]:
    labels = t.get("labels")
    return labels if isinstance(labels, list) else []
