"""The usage ledger: one JSON line per agent launch, appended. It lives in the owner's state folder, out of a slot's reach.

It is what routing reads to know which license is exhausted, and what a spending cap or a capacity view would read later.
Unknown is not zero: a count the CLI did not report is ``null``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING

from any_route import closed

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = ["LEDGER", "append", "gate_row", "launches", "ledger_path", "read", "report", "run_row"]

LEDGER = "usage.jsonl"
_SUMMED = ("input", "cached", "output", "requests", "cost_usd", "seconds")


type Row = dict[str, object]


def ledger_path(repo: Path, env: Mapping[str, str]) -> Path:
    """``$XDG_STATE_HOME/yose/<repo name>-<digest of its path>/usage.jsonl``, else under ``~/.local/state``."""
    base = Path(env["XDG_STATE_HOME"]) if env.get("XDG_STATE_HOME") else Path(env.get("HOME", "~")).expanduser() / ".local" / "state"
    return base / "yose" / f"{repo.name}-{hashlib.sha256(str(repo).encode()).hexdigest()[:12]}" / LEDGER


def gate_row(run: str, node: str, attempt: int, *, ok: bool, at: float) -> Row:
    """What a gate said about the run's work so far."""
    return {"kind": "gate", "at": at, "run": run, "node": node, "attempt": attempt, "ok": ok}


def run_row(run: str, state: str, at: float) -> Row:
    """How a run ended (done, failed, stuck, waiting); the newest row of a run is its state. Done is accepted work."""
    return {"kind": "run", "at": at, "run": run, "state": state}


def launches(rows: Iterable[Mapping[str, object]]) -> list[Mapping[str, object]]:
    return [row for row in rows if row.get("kind", "launch") == "launch"]


def append(path: Path, row: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, sort_keys=True) + "\n")


def read(path: Path) -> list[Row]:
    """Every whole row; a torn last line (a writer died) is skipped."""
    if not path.is_file():
        return []
    rows: list[Row] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def report(rows: Iterable[Mapping[str, object]], now: float, retry_unknown_s: int = 1800) -> list[Row]:
    """Per license and model: launches, launches that finished, launches that ran on usage credits, the runs they served and how
    many of those ended done (accepted work: every gate green at the end) or saw a red gate on the way, summed counts (``null`` when
    any launch left one out), and whether the license is exhausted now and until when. ``cost_usd`` is the CLI's own figure: on a
    subscription it is what the tokens would have cost, not money spent."""
    rows = list(rows)
    shut = closed(launches(rows), now, retry_unknown_s)
    ended = {str(row.get("run")): row.get("state") for row in rows if row.get("kind") == "run"}
    red = {str(row.get("run")) for row in rows if row.get("kind") == "gate" and row.get("ok") is False}
    groups: dict[tuple[str, str], list[Mapping[str, object]]] = {}
    for row in launches(rows):
        groups.setdefault((str(row.get("license", "")), str(row.get("model", ""))), []).append(row)
    out: list[Row] = []
    for (name, model), items in sorted(groups.items()):
        line: Row = {"license": name, "model": model, "launches": len(items), "done": sum(1 for r in items if r.get("state") == "done")}
        for key in _SUMMED:
            values = [r.get(key) for r in items]
            known = [v for v in values if isinstance(v, (int, float))]
            line[key] = sum(known) if len(known) == len(values) else None
        until = max(shut.get(name, 0.0), shut.get(f"{name}/{model}", 0.0))
        line["exhausted_until"] = until or None
        line["on_credits"] = sum(1 for r in items if r.get("on_credits"))
        runs = {str(r.get("run")) for r in items}
        line["runs"] = len(runs)
        line["accepted_runs"] = sum(1 for run in runs if ended.get(run) == "done")
        line["runs_with_a_red_gate"] = len(runs & red)
        line["last_at"] = items[-1].get("at")
        out.append(line)
    return out
