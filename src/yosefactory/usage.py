"""Where the usage ledger lives and what ``yose usage`` shows. The ledger itself is shelf's any-usage: a reservation before each
launch, the settled row after it, the gate's verdict on every launch it judged."""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from any_route import closed
from any_usage import Ledger, Row, report

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = ["LEDGER", "judge", "ledger_path", "summary"]

LEDGER = "usage.jsonl"


def ledger_path(repo: Path, env: Mapping[str, str]) -> Path:
    """``$XDG_STATE_HOME/yose/<repo name>-<digest of its path>/usage.jsonl``, else under ``~/.local/state``.

    Out of a slot's reach: a run must not be able to forge the quota or erase the spend the next run reads.
    """
    base = Path(env["XDG_STATE_HOME"]) if env.get("XDG_STATE_HOME") else Path(env.get("HOME", "~")).expanduser() / ".local" / "state"
    return base / "yose" / f"{repo.name}-{hashlib.sha256(str(repo).encode()).hexdigest()[:12]}" / LEDGER


def judge(ledger: Ledger, run: str, *, ok: bool) -> int:
    """Write a gate's verdict on every finished launch of ``run`` that has none yet: accepted or rejected. Returns how many.

    A launch judged red and repaired later keeps ``rejected``; the repair's own launches get the later verdict.
    """
    judged = 0
    for row in ledger.read():
        if row.run == run and row.state != "reserved" and not row.disposition:
            ledger.annotate(row.attempt_id, "accepted" if ok else "rejected")
            judged += 1
    return judged


def summary(rows: Iterable[Row], now: float, retry_unknown_s: int = 1800) -> list[dict[str, object]]:
    """A line per license and model (launches, finished, accepted by a gate, on usage credits, sums that are ``None`` when any
    launch left the count out) and until when it is closed. ``cost_usd`` is the CLI's own figure: on a subscription it is what the
    tokens would have cost, not money spent."""
    rows = tuple(rows)
    shut = closed([row.to_json() for row in rows], now, retry_unknown_s)
    out: list[dict[str, object]] = []
    for line in report(rows):
        until = max(shut.get(line.license, 0.0), shut.get(f"{line.license}/{line.model}", 0.0))
        row: dict[str, object] = dict(asdict(line))
        row["cost_usd"] = None if line.cost_usd is None else float(line.cost_usd)
        row["exhausted_until"] = until or None
        out.append(row)
    return out
