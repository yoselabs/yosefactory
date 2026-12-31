"""When the owner was last here: one small file, touched by the page's own requests."""

from __future__ import annotations

import json
import os
import threading
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

__all__ = ["GAP_S", "Visits"]

GAP_S = 30 * 60.0


class Visits:
    """A visit is a run of requests with no gap over ``GAP_S``; ``before`` is when the previous visit was last seen."""

    def __init__(self, repo: Path, clock: Callable[[], float] = time.time) -> None:
        self._path = repo / ".yose" / "visits.json"
        self._clock = clock
        self._lock = threading.Lock()

    def _read(self) -> dict[str, float | None]:
        try:
            found = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return (
            {k: v for k, v in found.items() if k in {"last", "before"} and isinstance(v, (int, float))} if isinstance(found, dict) else {}
        )

    def touch(self) -> None:
        now = self._clock()
        with self._lock:
            state = self._read()
            last = state.get("last")
            if last is not None and now - last <= GAP_S:
                state["last"] = now
            else:
                state = {"before": last, "last": now} if last is not None else {"last": now}
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            tmp.replace(self._path)

    def before(self) -> float | None:
        with self._lock:
            return self._read().get("before")
