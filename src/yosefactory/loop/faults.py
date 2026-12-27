"""Named points where a test kills the loop, to prove a restart goes on from any of them.

``YOSE_LOOP_DIE_AT=claim.after`` (or ``claim.after:2`` for the second time it is reached) ends the process there at once, with
no cleanup, as ``kill -9`` would. Unset, a point costs one dictionary lookup.
"""

from __future__ import annotations

import os

__all__ = ["POINTS", "point"]

POINTS = (
    "claim.before",  # the intent row is written, the tracker claim is not taken
    "claim.after",  # the tracker claim is taken, the row still says claiming
    "launch.before-row",  # the run's spec is written, the row still says queued
    "launch.before-spawn",  # the row says running, no process exists
    "launch.after-spawn",  # the process runs, the loop dies beside it
    "finish.before",  # a result is read, nothing is acted on
    "finish.closed",  # the ticket is closed in the tracker, the row still says running
    "park.released",  # a failed ticket is noted and released, the row still says running
    "wait.before",  # a quota wait is read, the row still says running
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
