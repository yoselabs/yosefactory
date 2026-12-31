from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

from any_agent.events import (
    Cmd,
    CmdEnd,
    HarnessError,
    Msg,
    RateLimit,
    Reconnecting,
    Stall,
    Tokens,
    Tool,
    ToolEnd,
    TurnDone,
    WaitingForNetwork,
)

if TYPE_CHECKING:
    from pathlib import Path

    from any_agent.events import HarnessEvent

__all__ = ["EventLog", "NodeSink"]

_OUT = 4000


class EventLog:
    def __init__(self, path: Path) -> None:
        self.path = path

    def write(self, type_: str, **fields: object) -> None:
        line = json.dumps({"at": time.time(), "type": type_, **fields}, ensure_ascii=False, default=str)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            return

    def sink(self, node: str, attempt: int, model: str = "", harness: str = "") -> NodeSink:
        return NodeSink(self, node, attempt, model, harness)


class NodeSink:
    def __init__(self, log: EventLog, node: str, attempt: int, model: str, harness: str) -> None:
        self._log, self._tag = log, {"node": node, "attempt": attempt}
        self._model, self._harness = model, harness

    def _w(self, type_: str, **fields: object) -> None:
        self._log.write(type_, **self._tag, **fields)

    def started(self, pid: int) -> None:
        self._w("start", pid=pid, model=self._model, harness=self._harness)

    def poll(self, idle_s: float) -> None:
        pass

    def end(self, status: str, cost_usd: float | None = None) -> None:
        self._w("end", status=status, cost_usd=cost_usd)

    def feed(self, e: HarnessEvent) -> None:
        try:
            self._feed(e)
        except Exception:
            return

    def _feed(self, e: HarnessEvent) -> None:
        if isinstance(e, (Cmd, Tool, CmdEnd, ToolEnd)):
            self._call(e)
        elif isinstance(e, Msg):
            self._w("assistant", text=e.text, final=e.final)
        elif isinstance(e, Tokens):
            self._tokens(e)
        elif isinstance(e, TurnDone):
            if e.usage is not None:
                self._tokens(e.usage)
        elif isinstance(e, HarnessError):
            self._w("error", text=e.text)
        elif isinstance(e, Stall):
            self._w("system", text=f"no output for {e.secs:.0f}s")
        elif isinstance(e, (Reconnecting, WaitingForNetwork, RateLimit)):
            self._w("system", text=type(e).__name__, detail=getattr(e, "text", ""))

    def _call(self, e: Cmd | Tool | CmdEnd | ToolEnd) -> None:
        text = e.text if isinstance(e, (Cmd, CmdEnd)) else f"{e.name} {e.arg}".strip()
        if isinstance(e, (Cmd, Tool)):
            self._w("tool", id=e.id, text=text, done=False)
        else:
            self._end(e.id, text, e.exit if isinstance(e, CmdEnd) else None, e.secs, e.out)

    def _end(self, id_: str | None, text: str, exit_: int | None, secs: float | None, out: str | None) -> None:
        ms = None if secs is None else round(secs * 1000)
        self._w("tool", id=id_, text=text, done=True, ok=exit_ in {None, 0}, exit=exit_, ms=ms, out=(out or "")[-_OUT:])

    def _tokens(self, t: Tokens) -> None:
        c = getattr(t, "context", None)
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
