"""The processes under a run, noted while it lives so they can be ended after it is gone.

The agent CLI gets a session of its own (any-agent), so a signal to the run's process group does not reach it, and once the
run is dead the process table no longer links the two. A note is ``{pid: start token}``; a process is only ever signalled
while both still match, so a pid the system gave to something else is never hit.
"""

from __future__ import annotations

import contextlib
import os

from stream_proc import proctable

__all__ = ["end", "note"]


def note(root: int) -> dict[str, object]:
    """``root`` and everything under it now."""
    noted: dict[str, object] = {str(p.pid): p.start for p in proctable.descendants(root)}
    noted[str(root)] = proctable.proc_start(root)
    return noted


def end(noted: dict[str, object], sig: int, *, spare: int = 0) -> None:
    """Signal every noted process that is still the same process, with its group when it leads one; never ``spare``."""
    for key, start in noted.items():
        pid = int(key)
        if pid == spare or not isinstance(start, str) or not proctable.alive(pid, start):
            continue
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, sig)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            if os.getpgid(pid) == pid:
                os.killpg(pid, sig)
