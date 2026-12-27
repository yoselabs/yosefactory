"""The run's event file: what the agent did, as it happens, for a UI to follow live.

One append-only JSON-lines file per run (``.yose/events/<run>.jsonl``), beside the journal and apart from it: the journal stays small and
is what resume reads; this file is only ever appended to and nothing in the runner reads it back. A line is a plain object
with ``at`` (epoch seconds), ``type``, ``node`` and ``attempt``, and, by type:

- ``start`` / ``end``: an agent run began (``model``, ``pid``) or finished (``status``, ``cost_usd``, null when unknown);
- ``tool``: a command or tool call began (``id``, ``text``), or ended (same ``id`` and ``text`` plus ``ok``, ``exit``, ``ms``, ``out``);
- ``assistant``: a message from the model (``text``, ``final``);
- ``tokens``: ``input``, ``cached``, ``output``, ``cache_write`` and the context window (``context``, ``window``, ``compactions``);
- ``error`` / ``system``: a harness error, a stall, a reconnect or a rate limit (``text``).

Events come from shelf's any-agent, which already parses the agent's stream: this file only writes them down.
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from any_agent.events import HarnessEvent

__all__ = ["EventLog", "NodeSink"]

_OUT = 4000


class EventLog:
    """Appends one JSON object per line; every line is flushed, so a reader sees events as they happen."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def write(self, type_: str, **fields: object) -> None:
        line = json.dumps({"at": time.time(), "type": type_, **fields}, ensure_ascii=False, default=str)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def sink(self, node: str, attempt: int, model: str = "") -> NodeSink:
        """A live sink for any-agent's ``run``: its events go in this file, tagged with the node and the attempt."""
        return NodeSink(self, node, attempt, model)


class NodeSink:
    """any-agent's ``LiveSink`` for one attempt of one node."""

    def __init__(self, log: EventLog, node: str, attempt: int, model: str) -> None:
        self._log, self._tag, self._model = log, {"node": node, "attempt": attempt}, model

    def _w(self, type_: str, **fields: object) -> None:
        self._log.write(type_, **self._tag, **fields)

    def started(self, pid: int) -> None:
        self._w("start", pid=pid, model=self._model)

    def poll(self, idle_s: float) -> None:
        pass

    def end(self, status: str, cost_usd: float | None = None) -> None:
        try:
            self._w("end", status=status, cost_usd=cost_usd)
        except OSError:
            return

    def feed(self, e: HarnessEvent) -> None:
        try:
            self._feed(e)
        except Exception:  # noqa: BLE001  # recording must never stop the agent run it watches
            return

    def _feed(self, e: HarnessEvent) -> None:
        name = type(e).__name__
        if name in ("Cmd", "Tool"):
            self._w("tool", id=e.id, text=_text(e), done=False)
        elif name in ("CmdEnd", "ToolEnd"):
            exit_ = getattr(e, "exit", None)
            ms = None if e.secs is None else round(e.secs * 1000)
            self._w("tool", id=e.id, text=_text(e), done=True, ok=exit_ in (None, 0), exit=exit_, ms=ms, out=(e.out or "")[-_OUT:])
        elif name == "Msg":
            self._w("assistant", text=e.text, final=e.final)
        elif name in ("Tokens", "TurnDone"):
            t = e.usage if name == "TurnDone" else e
            if t is not None:
                c = getattr(t, "context", None)  # the pinned any-agent may not report the window yet
                self._w(
                    "tokens",
                    input=t.in_,
                    cached=t.cached,
                    output=t.out,
                    cache_write=t.cache_write,
                    context=c.tokens if c else None,
                    window=c.window_tokens if c else None,
                    compactions=c.compactions if c else None,
                )
        elif name == "HarnessError":
            self._w("error", text=e.text)
        elif name == "Stall":
            self._w("system", text=f"no output for {e.secs:.0f}s")
        elif name in ("Reconnecting", "WaitingForNetwork", "RateLimit"):
            self._w("system", text=name, detail=getattr(e, "text", ""))


def _text(e: object) -> str:
    """A command's text; a tool call reads ``Name arg`` (``Read src/a.py``)."""
    name = getattr(e, "name", None)
    return f"{name} {e.arg}".strip() if name else e.text  # type: ignore[attr-defined]
