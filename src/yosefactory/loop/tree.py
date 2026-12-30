from __future__ import annotations

import contextlib
import os

from stream_proc import proctable

__all__ = ["end", "note"]


def note(root: int) -> dict[str, object]:
    noted: dict[str, object] = {str(p.pid): p.start for p in proctable.descendants(root)}
    noted[str(root)] = proctable.proc_start(root)
    return noted


def end(noted: dict[str, object], sig: int, *, spare: int = 0) -> None:
    for key, start in noted.items():
        pid = int(key)
        if pid == spare or not isinstance(start, str) or not proctable.alive(pid, start):
            continue
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, sig)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            if os.getpgid(pid) == pid:
                os.killpg(pid, sig)
