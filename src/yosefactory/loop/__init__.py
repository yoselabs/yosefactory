"""The always-on loop: keeps the factory busy on one machine without a person starting each run.

``python -m yosefactory.loop run`` takes ready tickets from the tracker, runs each with ``yose run`` in a process of its own,
wakes runs that waited for quota, stops runs that hang, and goes on after a kill or a reboot without starting a ticket twice.
Read :mod:`yosefactory.loop.supervisor` first.
"""

from pathlib import Path

from yosefactory.loop.config import Config, load
from yosefactory.loop.procs import Procs
from yosefactory.loop.state import Store, Work
from yosefactory.loop.supervisor import AlreadyRunningError, Loop, request_stop
from yosefactory.loop.tracker import LocalTracker
from yosefactory.serve.intents import Inbox

__all__ = ["AlreadyRunningError", "Config", "LocalTracker", "Loop", "Procs", "Store", "Work", "build", "load", "request_stop"]


def build(repo: Path, config: Config) -> Loop:
    """The loop for ``repo`` with the local ticket file as its tracker (until shelf any-tracker's dispatch is tagged)."""
    state = repo / ".yose"
    store = Store(state / "loop" / "loop.sqlite")
    config = config.named(store.meta("holder"))
    store.set_meta("holder", config.holder)
    return Loop(
        repo,
        config,
        LocalTracker(state / "tickets.json"),
        store,
        Procs(state / "loop" / "runs", state / "leases", state / "events"),
        intents=lambda run_id: [(intent.kind, intent.id) for intent in Inbox(repo).pending(run_id)],
    )
