from collections.abc import Callable
from pathlib import Path

from yosefactory.loop.config import Config, load
from yosefactory.loop.procs import Procs
from yosefactory.loop.state import Store, Work
from yosefactory.loop.supervisor import AlreadyRunningError, Loop, Services, request_stop
from yosefactory.loop.tracker import LocalTracker
from yosefactory.serve.intents import Inbox

__all__ = ["AlreadyRunningError", "Config", "LocalTracker", "Loop", "Procs", "Services", "Store", "Work", "build", "load", "request_stop"]


def build(repo: Path, config: Config, features: Callable[[], None] | None = None) -> Loop:
    state = repo / ".yose"
    store = Store(state / "loop" / "loop.sqlite")
    config = config.named(store.meta("holder"))
    store.set_meta("holder", config.holder)
    return Loop(
        repo,
        config,
        Services(
            tickets=LocalTracker(state / "tickets.json"),
            store=store,
            launcher=Procs(state / "loop" / "runs", state / "leases", state / "events"),
            features=features,
            intents=lambda run_id: [(intent.kind, intent.id) for intent in Inbox(repo).pending(run_id)],
        ),
    )
