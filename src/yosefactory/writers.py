"""The processes a slot's nodes started, kept beside the slot, so a slot is not handed out while one of them still runs.

A lease is a kernel lock held by the runner. When only the runner dies (an OOM kill, a supervisor's stop), the lock frees
but the node's child lives on and keeps writing in the slot. Every child is its own process group, noted here when it
starts and forgotten when it ends; a group that is still there marks the slot as in use.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["alive", "forget", "note", "stop", "stop_mine"]

_mine: set[int] = set()


def _file(slot: Path) -> Path:
    return slot.parent / f"{slot.name}.writers"


def _born(pid: int) -> str:
    """When ``pid`` started, as ps prints it; empty when there is no such process. Tells a group from a later reuse of its id."""
    done = subprocess.run(("ps", "-o", "lstart=", "-p", str(pid)), check=False, capture_output=True, text=True)
    return done.stdout.strip()


def _read(slot: Path) -> list[tuple[int, str]]:
    try:
        lines = _file(slot).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [(int(pid), born) for pid, _, born in (line.partition(" ") for line in lines) if pid.isdigit()]


def _write(slot: Path, rows: list[tuple[int, str]]) -> None:
    _file(slot).write_text("".join(f"{pid} {born}\n" for pid, born in rows), encoding="utf-8")


def note(slot: Path, pgid: int) -> None:
    """Record that process group ``pgid`` (its leader's pid) was started for a node in ``slot``."""
    _mine.add(pgid)
    _write(slot, [*_read(slot), (pgid, _born(pgid))])


def forget(slot: Path, pgid: int) -> None:
    """The group ended (or was killed whole)."""
    _mine.discard(pgid)
    _write(slot, [row for row in _read(slot) if row[0] != pgid])


def alive(slot: Path) -> tuple[int, ...]:
    """The noted groups that still have a process. A leader with another start time is a reuse of the id, not the group."""
    out: list[int] = []
    for pgid, born in _read(slot):
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            continue
        except PermissionError:
            continue  # another user's group took the id
        now = _born(pgid)
        if not now or now == born:  # the leader is gone but members remain, or it is the same leader
            out.append(pgid)
    return tuple(out)


def stop(slot: Path) -> tuple[int, ...]:
    """Kill every noted group that still runs and forget them all; returns the groups that were killed."""
    killed = alive(slot)
    for pgid in killed:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pgid, signal.SIGKILL)
    _write(slot, [])
    return killed


def stop_mine() -> None:
    """Kill the groups this process started and has not seen end: what a runner told to stop does before it goes."""
    for pgid in tuple(_mine):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pgid, signal.SIGKILL)
