"""The loop's settings: defaults, then ``<repo>/.yose/loop.toml``, then what the command line names.

They describe this machine (how many tickets at once, how long to wait), not the project, so they live with the factory's local
state and not in ``yose.toml``, which is read from a git ref.
"""

from __future__ import annotations

import socket
import tomllib
from dataclasses import dataclass, fields, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["Config", "load"]


@dataclass(frozen=True, slots=True)
class Config:
    workflow: str = ""  # the workflow file every ticket runs
    label: str = "factory"  # tickets with this label are the factory's
    base: str = "origin/main"
    holder: str = ""  # the name claims are taken under; it must be the same after a restart
    max_parallel: int = 1  # tickets held at once, waiting ones included (each keeps its slot)
    budget_usd: float | None = None
    tick_s: float = 1.0
    poll_s: float = 30.0  # how often the tracker is asked for ready tickets
    renew_s: float = 60.0  # how often held claims are renewed
    stall_s: float = 1800.0  # a run that records events and then records none for this long is stopped
    max_run_s: float = 6 * 3600.0  # one launch may not live longer
    spawn_grace_s: float = 15.0  # how long a launch may take to show its lock before it counts as dead
    kill_grace_s: float = 12.0  # a stopped run gets this long to stop its agent itself (any-agent takes 5 s) before it is forced;
    # launchd forces the loop itself 20 s after asking it to end, so this stays well under that
    backoff_s: float = 30.0  # the wait after a first dead launch; it doubles each time
    max_crashes: int = 3  # launches of one ticket that may die without a result before it is parked
    max_launches: int = 20  # launches of one ticket in all, quota wake-ups included
    trip_after: int = 3  # tickets parked in a row before the loop stops taking new ones

    def named(self, remembered: str = "") -> Config:
        """With a holder name. ``remembered`` is the one this repo's loop used before: a host name changes with the network,
        and a loop that came back under another name would find every claim of its own stale."""
        return self if self.holder else replace(self, holder=remembered or f"yose@{socket.gethostname()}")


def load(repo: Path, **given: object) -> Config:
    """``given`` entries that are None are not set; an unknown name in the file or in ``given`` is an error."""
    path = repo / ".yose" / "loop.toml"
    values: dict[str, object] = dict(tomllib.loads(path.read_text(encoding="utf-8"))) if path.is_file() else {}
    values.update({k: v for k, v in given.items() if v is not None})
    known = {f.name for f in fields(Config)}
    if unknown := sorted(set(values) - known):
        message = f"unknown loop setting: {', '.join(unknown)}"
        raise ValueError(message)
    return replace(Config(), **values)  # type: ignore[arg-type]
