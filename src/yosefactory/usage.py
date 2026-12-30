from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = ["LEDGER", "Spend", "append", "blocked", "gate_row", "last_session", "ledger_path", "read", "report", "run_row", "spent"]

LEDGER = "usage.jsonl"
_LICENSE_WINDOWS = ("five_hour", "seven_day", "primary", "secondary")
_CREDIT_EXHAUSTION = ("credit_exhausted", "usage_credits")
_CLOSING = ("window_exhausted", "credit_exhausted", "usage_credits")
_SUMMED = ("input", "cached", "output", "requests", "cost_usd", "seconds")

_MAX_AHEAD_S = 8 * 24 * 3600

type Row = dict[str, object]


def ledger_path(repo: Path, env: Mapping[str, str]) -> Path:
    base = Path(env["XDG_STATE_HOME"]) if env.get("XDG_STATE_HOME") else Path(env.get("HOME", "~")).expanduser() / ".local" / "state"
    return base / "yose" / f"{repo.name}-{hashlib.sha256(str(repo).encode()).hexdigest()[:12]}" / LEDGER


def gate_row(run: str, node: str, attempt: int, *, ok: bool, at: float) -> Row:
    return {"kind": "gate", "at": at, "run": run, "node": node, "attempt": attempt, "ok": ok}


def run_row(run: str, state: str, at: float) -> Row:
    return {"kind": "run", "at": at, "run": run, "state": state}


def _launches(rows: Iterable[Mapping[str, object]]) -> list[Mapping[str, object]]:
    return [row for row in rows if row.get("kind", "launch") == "launch"]


def append(path: Path, row: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0, 2)
        size = stream.tell()
        if size:
            stream.seek(-1, 2)
        prefix = b"\n" if size and stream.read(1) != b"\n" else b""
        stream.write(prefix + (json.dumps(row, sort_keys=True) + "\n").encode("utf-8"))


def read(path: Path) -> list[Row]:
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


def blocked(rows: Iterable[Mapping[str, object]], now: float, retry_unknown_s: int) -> dict[str, float]:
    out: dict[str, float] = {}
    closed_at: dict[str, float] = {}
    for row in _launches(rows):
        name = str(row.get("license", ""))
        whole = row.get("window") in _LICENSE_WINDOWS or row.get("exhaustion") in _CREDIT_EXHAUSTION
        key = name if whole else f"{name}/{row.get('model', '')}"
        at, seconds = row.get("at"), row.get("seconds")
        started = float(at) if isinstance(at, (int, float)) else now
        ended = started + (float(seconds) if isinstance(seconds, (int, float)) else 0.0)
        if row.get("exhaustion") in _CLOSING:
            resets = row.get("resets_at")
            known = isinstance(resets, (int, float)) and not isinstance(resets, bool) and resets > ended
            out[key] = min(float(resets), ended + _MAX_AHEAD_S) if known else ended + retry_unknown_s
            closed_at[key] = ended
        elif row.get("state") == "done":
            # Only a launch that began after the window closed shows it is open again. A success that was already
            # running when another launch hit the limit (rows are written when a launch ends) says nothing about it.
            for reopened in (f"{name}/{row.get('model', '')}", name):
                if reopened in closed_at and started >= closed_at[reopened]:
                    out.pop(reopened, None)
                    closed_at.pop(reopened)
    return {key: until for key, until in out.items() if until > now}


@dataclass(frozen=True, slots=True)
class Spend:
    usd: float
    launches: int
    unknown: int


def spent(rows: Iterable[Mapping[str, object]], run: str) -> Spend:
    """Add up what one run's launches cost, retries included; a launch with no reported cost is counted apart, never as zero."""
    usd, launches, unknown = 0.0, 0, 0
    for row in _launches(rows):
        if row.get("run") != run:
            continue
        launches += 1
        cost = row.get("cost_usd")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool):
            usd += float(cost)
        else:
            unknown += 1
    return Spend(usd, launches, unknown)


def last_session(rows: Iterable[Mapping[str, object]], run: str, node: str) -> Mapping[str, object] | None:
    """Find the newest launch of ``node`` in ``run`` that left a session reference to resume."""
    found: Mapping[str, object] | None = None
    for row in _launches(rows):
        if row.get("run") == run and row.get("node") == node and isinstance(row.get("session"), str) and row["session"]:
            found = row
    return found


def report(rows: Iterable[Mapping[str, object]], now: float, retry_unknown_s: int = 1800) -> list[Row]:
    rows = list(rows)
    closed = blocked(rows, now, retry_unknown_s)
    ended = {str(row.get("run")): row.get("state") for row in rows if row.get("kind") == "run"}
    red = {str(row.get("run")) for row in rows if row.get("kind") == "gate" and row.get("ok") is False}
    groups: dict[tuple[str, str], list[Mapping[str, object]]] = {}
    for row in _launches(rows):
        groups.setdefault((str(row.get("license", "")), str(row.get("model", ""))), []).append(row)
    out: list[Row] = []
    for (name, model), items in sorted(groups.items()):
        line: Row = {"license": name, "model": model, "launches": len(items), "done": sum(1 for r in items if r.get("state") == "done")}
        for key in _SUMMED:
            values = [r.get(key) for r in items]
            known = [v for v in values if isinstance(v, (int, float))]
            line[key] = sum(known) if len(known) == len(values) else None
        until = max(closed.get(name, 0.0), closed.get(f"{name}/{model}", 0.0))
        line["exhausted_until"] = until or None
        line["on_credits"] = sum(1 for r in items if r.get("on_credits"))
        runs = {str(r.get("run")) for r in items}
        line["runs"] = len(runs)
        line["accepted_runs"] = sum(1 for run in runs if ended.get(run) == "done")
        line["runs_with_a_red_gate"] = len(runs & red)
        line["last_at"] = items[-1].get("at")
        out.append(line)
    return out
