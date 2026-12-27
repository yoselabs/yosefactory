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
_LICENSE_WINDOWS = ("five_hour", "seven_day", "primary", "secondary")
_CLOSING = ("window_exhausted", "credit_exhausted", "usage_credits")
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
    """License, or ``license/model``, -> when it opens again, from the newest launch of each.

    Only the vendor's own evidence closes one: a refused window, spent credit, or a plan that began billing usage credits on a
    license that does not allow them. A whole-plan window closes the license; any other closes the model, so a model's own weekly
    cap leaves its neighbours open. A reset nobody named is tried again ``retry_unknown_s`` after the launch ended. Only a launch
    that finished reopens: a hung or logged-out one says nothing about quota.
    """
    out: dict[str, float] = {}
    for row in rows:
        name = str(row.get("license", ""))
        whole = row.get("window") in _LICENSE_WINDOWS or row.get("exhaustion") in ("credit_exhausted", "usage_credits")
        key = name if whole else f"{name}/{row.get('model', '')}"
        if row.get("exhaustion") in _CLOSING:
            resets, at, seconds = row.get("resets_at"), row.get("at"), row.get("seconds")
            ended = (float(at) if isinstance(at, (int, float)) else now) + (float(seconds) if isinstance(seconds, (int, float)) else 0.0)
            out[key] = float(resets) if isinstance(resets, (int, float)) else ended + retry_unknown_s
        elif row.get("state") == "done":
            out.pop(f"{name}/{row.get('model', '')}", None)
            out.pop(name, None)
    return {key: until for key, until in out.items() if until > now}


def report(rows: Iterable[Mapping[str, object]], now: float, retry_unknown_s: int = 1800) -> list[Row]:
    """Per license and model: launches, launches that finished, launches that ran on usage credits, summed counts (``null`` when
    any launch left one out), and whether the license is exhausted now and until when. ``cost_usd`` is the CLI's own figure: on a
    subscription it is what the tokens would have cost, not money spent."""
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
        line["on_credits"] = sum(1 for r in items if r.get("on_credits"))
        line["last_at"] = items[-1].get("at")
        out.append(line)
    return out
