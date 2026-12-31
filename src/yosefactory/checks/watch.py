from __future__ import annotations

import contextlib
import datetime as dt
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from gate_runner import history, trace

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping
    from pathlib import Path

    from yosefactory.events import EventLog

__all__ = ["GateWatch", "queue_event"]

EVERY = 1.0
TAILED = 3


def _step(step: trace.Step) -> dict[str, object]:
    found: dict[str, object] = {"step": step.name, "state": step.state, "seconds": step.seconds, "lane": step.lane}
    optional = {
        "began": step.began,
        "ran": step.ran,
        "ended": step.ended,
        "wait": step.wait or None,
        "usualSec": step.usual.seconds if step.usual else None,
        "usualRuns": step.usual.runs if step.usual else None,
        "slow": True if step.slow else None,
        "why": step.why or None,
    }
    return found | {key: value for key, value in optional.items() if value is not None}


def queue_event(node: str, attempt: int, queue: Mapping[str, object], *, at: float) -> dict[str, object]:
    return {"node": node, "attempt": attempt, "at": at, "done": False, "verdict": "running", "queue": dict(queue), "steps": []}


@dataclass
class GateWatch:
    events: EventLog
    node: str
    attempt: int
    folder: Path
    label: str = ""
    clock: Callable[[], float] = time.time
    env: Mapping[str, str] = field(default_factory=dict)
    began: float = field(init=False)
    last: tuple[object, ...] | None = field(default=None, init=False)
    sent: float = field(default=0.0, init=False)

    def __post_init__(self) -> None:
        self.began = self.clock()

    def _mine(self, found: trace.Trace) -> bool:
        try:
            return dt.datetime.fromisoformat(found.started).timestamp() + 1 >= self.began
        except ValueError:
            return False

    def poll(self, *, final: bool = False) -> None:
        found = trace.read(self.folder, history.read(self.folder), now=self.clock())
        if isinstance(found, trace.Unreadable) or not self._mine(found):
            return
        steps = [_step(step) for step in found.steps]
        signature = (found.verdict, found.queue, tuple((s["step"], s["state"], s.get("wait"), s.get("slow")) for s in steps), final)
        now = self.clock()
        if signature == self.last or (not final and now - self.sent < EVERY):
            return
        event: dict[str, object] = {"node": self.node, "attempt": self.attempt, "at": now, "done": final, "steps": steps}
        event["verdict"] = found.verdict or "running"
        if found.label or self.label:
            event["label"] = found.label or self.label
        if found.queue:
            event["queue"] = found.queue
        if final:
            failed = [(step, original) for step, original in zip(steps, found.steps, strict=True) if original.state == "fail"]
            for step, original in failed[:TAILED]:
                tail = trace.log_tail(self.folder, original, self.env)
                if isinstance(tail, str) and tail:
                    step["tail"] = tail
        self.events.write("gate", **event)
        self.last, self.sent = signature, now

    @contextlib.contextmanager
    def watching(self) -> Generator[None]:
        stop = threading.Event()

        def loop() -> None:
            while not stop.wait(EVERY / 2):
                self.poll()

        thread = threading.Thread(target=loop, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=5)
            self.poll(final=True)
