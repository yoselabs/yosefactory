from __future__ import annotations

import calendar
import contextlib
import fcntl
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

__all__ = ["alive", "forget", "note", "stop", "stop_mine"]

_mine: set[int] = set()


def _file(slot: Path) -> Path:
    return slot.parent / f"{slot.name}.writers"


_FIXED = {"LC_ALL": "C", "LANG": "C", "TZ": "UTC"}
_LSTART = "%a %b %d %H:%M:%S %Y"


def _ask(*argv: str) -> str:
    try:
        return subprocess.run(argv, check=False, capture_output=True, text=True, env={**os.environ, **_FIXED}).stdout
    except OSError:
        return ""


def _born(pid: int) -> str:
    text = " ".join(_ask("ps", "-o", "lstart=", "-p", str(pid)).split())
    if not text:
        return ""
    try:
        return str(calendar.timegm(time.strptime(text, _LSTART)))
    except ValueError:
        return text.replace(" ", "_")


_BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
_SYSCTL = ("/usr/sbin/sysctl", "/sbin/sysctl", "sysctl")
_UNKNOWN = "?"
_boot_known: list[str] = []


def _boot() -> str:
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
    try:
        lines = _file(slot).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    now = _boot()
    rows = [(pid, *rest.partition(" ")) for pid, _, rest in (line.partition(" ") for line in lines)]
    return [(int(pid), born) for pid, boot, sep, born in rows if pid.isdigit() and sep and _same_boot(boot, now)]


def _same_boot(noted: str, now: str) -> bool:
    return noted == now or _UNKNOWN in {noted, now} or noted == "-"


def _write(slot: Path, rows: list[tuple[int, str]]) -> None:
    target = _file(slot)
    scratch = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    scratch.write_text("".join(f"{pid} {_boot()} {born}\n" for pid, born in rows), encoding="utf-8")
    scratch.replace(target)


_threads = threading.Lock()


@contextlib.contextmanager
def _exclusive(slot: Path) -> Generator[None]:
    """One writer at a time across threads and processes: a lost update would hide a live child from the slot."""
    with _threads, _file(slot).with_name(f"{_file(slot).name}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


_PENDING = "?"


def note(slot: Path, pgid: int) -> None:
    _mine.add(pgid)
    # Record the group first and ask `ps` for its birth afterwards: the child is already running, and a runner that dies
    # while `ps` is slow must not leave it unrecorded. A row without a birth counts as alive.
    with _exclusive(slot):
        _write(slot, [*_read(slot), (pgid, _PENDING)])
    born = _born(pgid)
    with _exclusive(slot):
        _write(slot, [(pid, born if pid == pgid and noted == _PENDING else noted) for pid, noted in _read(slot)])


def forget(slot: Path, pgid: int) -> None:
    _mine.discard(pgid)
    with _exclusive(slot):
        _write(slot, [row for row in _read(slot) if row[0] != pgid])


def alive(slot: Path) -> tuple[int, ...]:
    out: list[int] = []
    for pgid, born in _read(slot):
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            continue
        except PermissionError:
            continue
        now = _born(pgid)

        if not now or now == born or not born.isdigit():
            out.append(pgid)
    return tuple(out)


def stop(slot: Path) -> tuple[int, ...]:
    killed = alive(slot)
    for pgid in killed:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pgid, signal.SIGKILL)
    with _exclusive(slot):
        _write(slot, [row for row in _read(slot) if row[0] not in killed])
    return killed


_halted: set[Path] = set()
_all_halted: list[bool] = [False]


def halt(slot: Path) -> tuple[int, ...]:
    _halted.add(slot)
    return stop(slot)


def halted(slot: Path) -> bool:
    return _all_halted[0] or slot in _halted


def lift(slot: Path) -> None:
    _halted.discard(slot)


def stop_mine() -> None:
    _all_halted[0] = True
    for pgid in tuple(_mine):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pgid, signal.SIGKILL)
