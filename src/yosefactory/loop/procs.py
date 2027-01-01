from __future__ import annotations

import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from any_lease import Leases

from yosefactory.loop import tree
from yosefactory.loop.files import BUSY, document

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

__all__ = ["Launcher", "Procs", "Result", "Seen"]


@dataclass(frozen=True, slots=True)
class Result:
    state: str
    wake_at: float | None = None
    failed_node: str = ""
    detail: str = ""
    waiting_on: str = ""


@dataclass(frozen=True, slots=True)
class Seen:
    alive: bool
    result: Result | None = None
    busy: bool = False
    progress_at: float | None = None
    held_by: str = ""


class Launcher(Protocol):
    def alive(self, run_id: str) -> bool: ...

    def prepare(self, run_id: str, launch: int, argv: Sequence[str]) -> None: ...

    def spawn(self, run_id: str) -> None: ...

    def seen(self, run_id: str, launch: int) -> Seen: ...

    def ask(self, run_id: str) -> None: ...

    def kill(self, run_id: str, grace_s: float) -> None: ...


class Procs:
    def __init__(self, root: Path, leases: Path, events: Path) -> None:
        self._root = root
        self._leases_root = leases
        self._leases = Leases(leases)
        self._events = events
        self._children: dict[str, subprocess.Popen[bytes]] = {}
        self._noted: dict[str, dict[str, object]] = {}

    def alive(self, run_id: str) -> bool:
        child = self._children.get(run_id)
        return (child is not None and child.poll() is None) or self._leases.probe_claim(f"run/{run_id}").held

    def prepare(self, run_id: str, launch: int, argv: Sequence[str]) -> None:
        run_dir = self._root / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "result.json").unlink(missing_ok=True)
        spec = {"run_id": run_id, "launch": launch, "argv": list(argv), "leases": str(self._leases_root)}
        document(run_dir / "spec.json").write({**spec, "events": str(self._events / f"{run_id}.jsonl")})

    def spawn(self, run_id: str) -> None:
        run_dir = self._root / run_id
        with (run_dir / "out.log").open("ab") as log:
            self._children[run_id] = subprocess.Popen(
                (sys.executable, "-I", "-m", "yosefactory.loop.child", str(run_dir)),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )

    def seen(self, run_id: str, launch: int) -> Seen:
        child = self._children.get(run_id)
        code = child.poll() if child is not None else None
        result = self._result(run_id, launch)
        alive = self.alive(run_id)
        if alive and result is None:
            self._note(run_id)
        elif result is None:
            result = self._result(run_id, launch)
        else:
            alive = self._settle(run_id)
        if child is not None and code is not None:
            del self._children[run_id]
        if not alive:
            self._end_noted(run_id, signal.SIGKILL)
        events = self._events / f"{run_id}.jsonl"
        return Seen(
            alive,
            result,
            busy=code == BUSY and result is None,
            progress_at=events.stat().st_mtime if events.exists() else None,
            held_by=self._held_by(run_id) if alive else "",
        )

    def _held_by(self, run_id: str) -> str:
        child = self._children.get(run_id)
        if child is not None and child.poll() is None:
            return f"its child process {child.pid} has not exited"
        probe = self._leases.probe_claim(f"run/{run_id}")
        if probe.held:
            pid = probe.holder.pid if probe.holder is not None else None
            return f"the run lease is held by process {pid if pid is not None else 'unknown'}"
        return ""

    def _settle(self, run_id: str, within_s: float = 5.0) -> bool:
        deadline = time.monotonic() + within_s
        while self.alive(run_id) and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.alive(run_id)

    def _pid(self, run_id: str) -> int | None:
        child = self._children.get(run_id)
        if child is not None and child.poll() is None:
            return child.pid
        probe = self._leases.probe_claim(f"run/{run_id}")
        return probe.holder.pid if probe.held and probe.holder is not None else None

    def _note(self, run_id: str) -> None:
        pid = self._pid(run_id)
        if pid is None:
            return
        now = {**self._noted.get(run_id, {}), **tree.note(pid)}
        if now != self._noted.get(run_id):
            self._noted[run_id] = now
            document(self._root / run_id / "tree.json").write(now)

    def _end_noted(self, run_id: str, sig: int) -> None:
        noted = self._noted.get(run_id) or document(self._root / run_id / "tree.json").get() or {}
        tree.end(noted, sig)
        if sig == signal.SIGKILL and noted:
            self._noted.pop(run_id, None)
            (self._root / run_id / "tree.json").unlink(missing_ok=True)

    def _result(self, run_id: str, launch: int) -> Result | None:
        raw = document(self._root / run_id / "result.json").get()
        if raw is None or raw.get("launch") != launch:
            return None
        wake = raw.get("wake_at")
        return Result(
            str(raw.get("state", "error")),
            float(wake) if isinstance(wake, (int, float)) else None,
            str(raw.get("failed_node", "")),
            str(raw.get("detail", "")),
            str(raw.get("waiting_on", "")),
        )

    def ask(self, run_id: str) -> None:
        if self.alive(run_id):
            self._note(run_id)
            self._end_noted(run_id, signal.SIGTERM)

    def kill(self, run_id: str, grace_s: float) -> None:
        if not self.alive(run_id):
            return
        self.ask(run_id)
        deadline = time.monotonic() + grace_s
        while self.alive(run_id) and time.monotonic() < deadline:
            time.sleep(0.05)
        self._end_noted(run_id, signal.SIGKILL)
        child = self._children.pop(run_id, None)
        if child is not None:
            child.kill()
            child.wait()
        while self.alive(run_id) and time.monotonic() < deadline + 5:
            time.sleep(0.05)
