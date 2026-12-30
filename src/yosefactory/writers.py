"""The processes a slot's nodes started, kept beside the slot, so a slot is not handed out while one of them still runs.

A lease is a kernel lock held by the runner. When only the runner dies (an OOM kill, a supervisor's stop), the lock frees
but the node's child lives on and keeps writing in the slot. Every child is its own process group, noted here when it
starts and forgotten when it ends; a group that is still there marks the slot as in use.
"""

from __future__ import annotations

import calendar
import contextlib
import os
import re
import signal
import subprocess
import time
from pathlib import Path

__all__ = ["alive", "forget", "note", "stop", "stop_mine"]

_mine: set[int] = set()


def _file(slot: Path) -> Path:
    return slot.parent / f"{slot.name}.writers"


# ps prints a start time in the caller's time zone, and on macOS in the caller's language too. A row is noted by one process
# and read by another (the runner, then the loop or a later run), whose environments differ: both ask in the same fixed terms.
_FIXED = {"LC_ALL": "C", "LANG": "C", "TZ": "UTC"}
_LSTART = "%a %b %d %H:%M:%S %Y"


def _ask(*argv: str) -> str:
    """What ``argv`` prints, asked in fixed terms; empty when it cannot be run."""
    try:
        return subprocess.run(argv, check=False, capture_output=True, text=True, env={**os.environ, **_FIXED}).stdout
    except OSError:
        return ""


def _born(pid: int) -> str:
    """When ``pid`` started, in seconds since 1970 as ps reports it; empty when there is no such process, or no ps.

    Tells a group from a later reuse of its id. Text ps prints in a form this cannot read is kept as it is, without spaces.
    """
    text = " ".join(_ask("ps", "-o", "lstart=", "-p", str(pid)).split())
    if not text:
        return ""
    try:
        return str(calendar.timegm(time.strptime(text, _LSTART)))
    except ValueError:
        return text.replace(" ", "_")


_BOOT_ID = Path("/proc/sys/kernel/random/boot_id")  # Linux
_SYSCTL = ("/usr/sbin/sysctl", "/sbin/sysctl", "sysctl")  # macOS keeps it in /usr/sbin, which a narrowed PATH leaves out
_UNKNOWN = "?"
_boot_known: list[str] = []  # the answer once there is one: a lookup that failed is asked again, never remembered


def _boot() -> str:
    """What names this start of the machine, without a space: a row noted before a restart must never match a process after it.

    Linux's boot id, else the boot time macOS reports, else ``?`` (not known now). Nothing here depends on PATH.
    """
    if _boot_known:
        return _boot_known[0]
    found = ""
    try:
        found = _BOOT_ID.read_text(encoding="utf-8").strip()
    except OSError:
        for program in _SYSCTL:
            seen = re.search(r"sec = (\d+)", _ask(program, "-n", "kern.boottime"))
            if seen:
                found = seen.group(1)
                break
    if not found:
        return _UNKNOWN
    _boot_known.append(found)
    return found


def _read(slot: Path) -> list[tuple[int, str]]:
    """The rows that may be of this boot. A row of another known boot, or of the oldest format without one, is left out and so
    dropped. When this boot or the row's is not known, the row is kept: its process may be alive, and a slot is never taken
    for free on a guess (``alive`` still tells a reused id by its start time)."""
    try:
        lines = _file(slot).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    now = _boot()
    rows = [(pid, *rest.partition(" ")) for pid, _, rest in (line.partition(" ") for line in lines)]
    return [(int(pid), born) for pid, boot, sep, born in rows if pid.isdigit() and sep and _same_boot(boot, now)]


def _same_boot(noted: str, now: str) -> bool:
    return noted == now or _UNKNOWN in (noted, now) or noted == "-"  # "-" is how an earlier version wrote "not known"


def _write(slot: Path, rows: list[tuple[int, str]]) -> None:
    _file(slot).write_text("".join(f"{pid} {_boot()} {born}\n" for pid, born in rows), encoding="utf-8")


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
        # The leader is gone but members remain, or it is the same leader. A row from before start times were noted in
        # fixed terms cannot be compared: the group counts as alive until its id is gone, the side that keeps the slot safe.
        if not now or now == born or not born.isdigit():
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


_halted: set[Path] = set()
_all_halted: list[bool] = [False]


def halt(slot: Path) -> tuple[int, ...]:
    """``stop`` for a run that was cancelled: the node's thread lives on, and ``halted`` tells it not to launch again."""
    _halted.add(slot)
    return stop(slot)


def halted(slot: Path) -> bool:
    """True when the run in ``slot``, or this whole process, was told to stop: nothing more may be launched there."""
    return _all_halted[0] or slot in _halted


def lift(slot: Path) -> None:
    """A new run has the slot: an earlier cancel in this process no longer holds."""
    _halted.discard(slot)


def stop_mine() -> None:
    """Kill the groups this process started and has not seen end: what a runner told to stop does before it goes."""
    _all_halted[0] = True
    for pgid in tuple(_mine):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pgid, signal.SIGKILL)
