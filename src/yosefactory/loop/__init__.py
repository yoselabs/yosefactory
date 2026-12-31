import os
import time
from collections.abc import Callable
from pathlib import Path

from yosefactory import usage
from yosefactory.findings import Filer, Observer, enabled_on
from yosefactory.loop.config import Config, load
from yosefactory.loop.procs import Procs
from yosefactory.loop.state import Store, Work
from yosefactory.loop.supervisor import AlreadyRunningError, Loop, Services, request_stop
from yosefactory.loop.tracker import LocalTracker, TrackerError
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


def _safe_text(tickets: LocalTracker, ticket: str) -> str:
    try:
        return tickets.text(ticket)
    except TrackerError:
        return ""


def _observer(repo: Path, config: Config, store: Store, text: Callable[[str], str]) -> Observer | None:
    try:
        from any_tracker.beads import BeadsTracker  # noqa: PLC0415
        from beads_client import Bd  # noqa: PLC0415
    except ImportError:
        return None
    tracker = BeadsTracker(Bd(f"{config.holder}/findings", cwd=str(repo), env=dict(os.environ), timeout=20))
    runs = repo / ".yose" / "loop" / "runs"

    def notes(run_id: str) -> str | None:
        path = runs / run_id / "agent-findings.json"
        if path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as handle:
            return handle.read(4000).decode("utf-8", errors="replace")

    filer = Filer(tracker, store, lambda: enabled_on(repo, config.base), time.time)
    return Observer(filer, store, notes, text)


def build(repo: Path, config: Config, features: Callable[[], None] | None = None) -> Loop:
    state = repo / ".yose"
    store = Store(state / "loop" / "loop.sqlite")
    config = config.named(store.meta("holder"))
    store.set_meta("holder", config.holder)
    tickets = LocalTracker(state / "tickets.json")
    return Loop(
        repo,
        config,
        Services(
            tickets=tickets,
            observer=_observer(repo, config, store, lambda ticket: _safe_text(tickets, ticket)),
            store=store,
            launcher=Procs(state / "loop" / "runs", state / "leases", state / "events"),
            features=features,
            quota_open=_quota_open(repo),
            intents=lambda run_id: [(intent.kind, intent.id) for intent in Inbox(repo).pending(run_id)],
        ),
    )
