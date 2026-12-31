import os
from collections.abc import Callable
from pathlib import Path

from yosefactory import usage
from yosefactory.loop.config import Config, load
from yosefactory.loop.procs import Procs
from yosefactory.loop.state import Store, Work
from yosefactory.loop.supervisor import AlreadyRunningError, Loop, Services, request_stop
from yosefactory.loop.tracker import LocalTracker
from yosefactory.routing import DEFAULT, any_open, load_routes, routes_path
from yosefactory.serve.intents import Inbox

__all__ = ["AlreadyRunningError", "Config", "LocalTracker", "Loop", "Procs", "Services", "Store", "Work", "build", "load", "request_stop"]


def _quota_open(repo: Path) -> Callable[[float], bool]:
    def open_now(now: float) -> bool:
        path = routes_path(os.environ)
        routes = load_routes(path) if path.is_file() else DEFAULT
        rows = usage.read(usage.ledger_path(repo, os.environ))
        return any_open(routes, usage.blocked(rows, now, routes.retry_unknown_s), now)

    return open_now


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
            quota_open=_quota_open(repo),
            intents=lambda run_id: [(intent.kind, intent.id) for intent in Inbox(repo).pending(run_id)],
        ),
    )
