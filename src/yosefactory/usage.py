"""The usage ledger: one JSON line per agent launch in ``<repo>/.yose/usage.jsonl``, appended, never rewritten.

It is what routing reads to know which license is exhausted, and what a spending cap or a capacity view would read later.
Unknown is not zero: a count the CLI did not report is ``null``.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

__all__ = ["LEDGER", "append", "blocked", "read", "report"]

LEDGER = "usage.jsonl"
_MODEL_WINDOWS = ("seven_day_opus", "seven_day_sonnet")
_SUMMED = ("input", "cached", "output", "requests", "cost_usd", "seconds")

type Row = dict[str, object]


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


def blocked(rows: Iterable[Mapping[str, object]], now: float, retry_unknown_s: int) -> dict[str, float]:
    """License (or ``license/model`` for a per-model weekly window) -> when it opens again, from the newest launch of each.

    Only the vendor's own exhaustion evidence blocks. A window that named no reset is tried again ``retry_unknown_s`` after the row.
    """
    out: dict[str, float] = {}
    for row in rows:
        name = str(row.get("license", ""))
        key = f"{name}/{row.get('model', '')}" if row.get("window") in _MODEL_WINDOWS else name
        if row.get("exhaustion") in ("window_exhausted", "credit_exhausted"):
            resets, at = row.get("resets_at"), row.get("at")
            until = (
                float(resets)
                if isinstance(resets, (int, float))
                else (float(at) if isinstance(at, (int, float)) else now) + retry_unknown_s
            )
            out[key] = until
        else:
            out.pop(key, None)  # a later launch got through: the window is open
            out.pop(name, None)
    return {key: until for key, until in out.items() if until > now}


def report(rows: Iterable[Mapping[str, object]], now: float, retry_unknown_s: int = 1800) -> list[Row]:
    """Per license and model: launches, launches that finished, summed counts (``null`` when any launch left one out), and whether
    the license is exhausted now and until when."""
    rows = list(rows)
    closed = blocked(rows, now, retry_unknown_s)
    groups: dict[tuple[str, str], list[Mapping[str, object]]] = {}
    for row in rows:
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
        line["last_at"] = items[-1].get("at")
        out.append(line)
    return out
