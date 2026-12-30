from __future__ import annotations

import os

__all__ = ["POINTS", "point"]

POINTS = (
    "claim.before",
    "claim.after",
    "launch.before-row",
    "launch.before-spawn",
    "launch.after-spawn",
    "finish.before",
    "finish.closed",
    "park.released",
    "wait.before",
)
_hits: dict[str, int] = {}


def point(name: str) -> None:
    spec = os.environ.get("YOSE_LOOP_DIE_AT")
    if not spec:
        return
    want, _, nth = spec.partition(":")
    if want != name:
        return
    _hits[name] = _hits.get(name, 0) + 1
    if _hits[name] >= int(nth or 1):
        os._exit(70)
