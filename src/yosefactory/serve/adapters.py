from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from any_agent.harnesses import codex_quota
from any_slot import Check
from any_slot import Config as SlotConfig
from any_slot import Pool as SlotPool

from yosefactory.routing import DEFAULT, load_routes, routes_path
from yosefactory.serve.model import SlotRow
from yosefactory.serve.sources import RUN_ID, Row
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from yosefactory.serve.intents import Intent
    from yosefactory.serve.model import ReadModel

__all__ = [
    "codex_meters",
    "configured_lanes",
    "feature_pool",
    "file_tracker",
    "pool_slots",
    "relaunch",
    "use_feature_pool",
    "watch_warnings",
]


def pool_slots(repo: Path, *, every: float = 2.0) -> Callable[[], Sequence[SlotRow]]:
    pool = Pool(repo, dict(os.environ))
    kept: list[tuple[float, tuple[SlotRow, ...]]] = []

    def rows() -> Sequence[SlotRow]:
        now = time.monotonic()
        if not kept or now - kept[0][0] >= every:
            kept[:] = [(now, tuple(SlotRow(s.name, s.state, s.files) for s in pool.status()))]
        return kept[0][1]

    return rows


_SLOT_STATES = {"acquired": "leased", "dirty": "blocked", "broken": "broken", "ready": "free", "unprepared": "unprepared"}
_FRESH_S = 2.0
_ROUTES_EVERY_S = 30.0


class _Inert:
    def __init__(self, inputs: tuple[str, ...]) -> None:
        self._inputs = inputs

    @property
    def inputs(self) -> tuple[str, ...]:
        return self._inputs

    @property
    def probe(self) -> bool:
        return False

    def prepare(self, path: Path) -> Check:
        return Check(ok=path.exists())

    def ready(self, path: Path) -> Check:
        return Check(ok=path.exists())


def feature_pool(
    repo: Path, inputs: tuple[str, ...], env: Mapping[str, str] | None = None
) -> tuple[Callable[[], Sequence[SlotRow]], Callable[[], frozenset[str]]]:
    state = repo / ".yose" / "feature"
    pool = SlotPool(
        repo, _Inert(inputs), dict(os.environ if env is None else env), SlotConfig(root=state / "slots", state=state / "slot-state")
    )
    kept: list[tuple[float, tuple[SlotRow, ...], frozenset[str]]] = []

    def load() -> tuple[tuple[SlotRow, ...], frozenset[str]]:
        now = time.monotonic()
        if not kept or now - kept[0][0] >= _FRESH_S:
            rows = tuple(
                SlotRow(f"feature/{s.name}", _SLOT_STATES.get(s.state, "free"), s.files, s.owner, s.ticket, s.why) for s in pool.slots()
            )
            kept[:] = [(now, rows, frozenset(w.run for w in pool.saved() if w.run))]
        return kept[0][1], kept[0][2]

    return (lambda: load()[0]), (lambda: load()[1])


def use_feature_pool(model: ReadModel, repo: Path, inputs: tuple[str, ...]) -> None:
    feature_rows, model.parked = feature_pool(repo, inputs)
    ticket_rows = model.slots
    model.slots = lambda: [*ticket_rows(), *feature_rows()]


def configured_lanes(env: Mapping[str, str] | None = None, *, clock: Callable[[], float] = time.monotonic) -> Callable[[], Sequence[Row]]:
    environ = dict(os.environ if env is None else env)
    kept: list[tuple[float, list[Row]]] = []

    def read() -> list[Row]:
        path = routes_path(environ)
        try:
            routes = load_routes(path) if path.is_file() else DEFAULT
        except (OSError, ValueError, KeyError):
            routes = DEFAULT
        return [
            {"name": lic.name, "harness": lic.harness, "unavailable": _missing(lic.harness, lic.exe, environ)} for lic in routes.licenses
        ]

    def rows() -> Sequence[Row]:
        if not kept or clock() - kept[0][0] >= _ROUTES_EVERY_S:
            kept[:] = [(clock(), read())]
        return kept[0][1]

    return rows


def _missing(harness: str, exe: str, env: Mapping[str, str]) -> str:
    program = exe or harness
    if shutil.which(program, path=env.get("PATH")) is None:
        return f"{program} is not installed on this machine"
    return ""


def file_tracker(repo: Path) -> Callable[[str], Row | None]:

    def ticket(run: str) -> Row | None:
        path = repo / ".yose" / "tickets" / f"{run}.json"
        if not RUN_ID.fullmatch(run) or not path.is_file():
            return None
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return found if isinstance(found, dict) and isinstance(found.get("title"), str) else None

    return ticket


def relaunch(repo: Path, model: ReadModel) -> Callable[[Intent], bool]:

    def launch(intent: Intent) -> bool:
        fold = model.run(intent.run)
        if fold is None or not fold.workflow or not fold.task:
            return False
        argv = [sys.executable, "-I", "-m", "yosefactory", "run", f"--workflow={fold.workflow}", f"--repo={repo}"]
        argv += [f"--task={fold.task}", f"--run-id={fold.run}"]
        if fold.base:
            argv.append(f"--base={fold.base}")
        if fold.budget_usd is not None:
            argv.append(f"--budget-usd={fold.budget_usd}")
        log = repo / ".yose" / "events" / f"{fold.run}.relaunch.log"
        with log.open("ab") as out:
            subprocess.Popen(argv, cwd=repo, stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
        return True

    return launch


def watch_warnings(repo: Path, *, every: float = 5.0) -> Callable[[float], Row] | None:
    try:
        scan = importlib.import_module("yosefactory.watch").scan_repo
    except (ImportError, AttributeError):
        return None
    kept: list[tuple[float, Row]] = []

    def warnings(now: float) -> Row:
        if not kept or time.monotonic() - kept[0][0] >= every:
            found = scan(repo, now)
            kept[:] = [(time.monotonic(), found if isinstance(found, dict) else {})]
        return kept[0][1]

    return warnings


_CODEX_FILES_EVERY_S = 60.0
_CODEX_ASK_EVERY_S = 600.0
_CODEX_STALE_S = 300.0


def codex_meters(env: Mapping[str, str], *, clock: Callable[[], float] = time.time) -> Callable[[], list[Row]]:
    state: dict[str, object] = {"rows": [], "files_at": float("-inf"), "ask_at": float("-inf"), "busy": False}
    lock = threading.Lock()

    def readings() -> tuple[codex_quota.QuotaReading, ...]:
        home = Path(env.get("CODEX_HOME") or Path(env.get("HOME", "~")).expanduser() / ".codex")
        found = codex_quota.read(home / "sessions", 2)
        if found and clock() - max(r.at for r in found) < _CODEX_STALE_S:
            return found
        with lock:
            asked = clock() - float(str(state["ask_at"])) >= _CODEX_ASK_EVERY_S
            if asked:
                state["ask_at"] = clock()
        return (codex_quota.read_fresh(dict(env)) or found) if asked else found

    def refresh() -> None:
        try:
            rows = [
                {
                    "window": w.label,
                    "usedPct": round(w.used_percent, 1),
                    "at": r.at,
                    **({"resetsAt": w.resets_at} if w.resets_at else {}),
                    "source": r.source,
                }
                for r in readings()[:1]
                for w in r.windows
            ]
            with lock:
                state["rows"] = rows
        except (OSError, ValueError, KeyError, ImportError, RuntimeError):
            return
        finally:
            with lock:
                state["busy"] = False

    def get() -> list[Row]:
        with lock:
            due = clock() - float(str(state["files_at"])) >= _CODEX_FILES_EVERY_S and state["busy"] is False
            if due:
                state["files_at"], state["busy"] = clock(), True
        if due:
            threading.Thread(target=refresh, daemon=True).start()
        with lock:
            rows = state["rows"]
            return list(rows) if isinstance(rows, list) else []

    return get
