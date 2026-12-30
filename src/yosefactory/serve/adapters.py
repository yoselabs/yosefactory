"""The real things behind the read model's seams: the slot pool, a ticket file per run, and starting a run again."""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import time
from typing import TYPE_CHECKING

from yosefactory.serve.model import SlotRow
from yosefactory.serve.sources import RUN_ID, Row
from yosefactory.slots import Pool

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from yosefactory.serve.intents import Intent
    from yosefactory.serve.model import ReadModel

__all__ = ["file_tracker", "pool_slots", "relaunch", "watch_warnings"]


def pool_slots(repo: Path, *, every: float = 2.0) -> Callable[[], Sequence[SlotRow]]:
    """The pool's own status. Asking runs git in every slot, so the answer is reused for ``every`` seconds."""
    pool = Pool(repo, dict(os.environ))
    kept: list[tuple[float, tuple[SlotRow, ...]]] = []

    def rows() -> Sequence[SlotRow]:
        now = time.monotonic()
        if not kept or now - kept[0][0] >= every:
            kept[:] = [(now, tuple(SlotRow(s.name, s.state, s.files) for s in pool.status()))]
        return kept[0][1]

    return rows


def file_tracker(repo: Path) -> Callable[[str], Row | None]:
    """A ticket per run in ``.yose/tickets/<run>.json`` (the contract's ``Ticket``), until a tracker adapter replaces this."""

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
    """Start ``yose run`` again for a retry, with what the run's own record says it was started with.

    The new process is the runner: it confirms the intent when it starts. A run with no record cannot be started from here:
    the answer is then ``False``. Values go as ``--name=value`` so a task that begins with ``--`` stays a value.
    """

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
    """The warnings detector (``yosefactory.watch.scan_repo``) when this checkout has it, asked at most once per ``every`` seconds.

    It reads every event file on each scan, so its answer is reused in between. ``None`` when the module is not there.
    """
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
