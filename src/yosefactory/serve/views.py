"""Views folded from runs for the UI's newer cubes: the stage stepper, quota waits and the comparison of a case's trials.

Shapes are the UI's own (shelf's ``ui-stages`` and ``ui-compare`` and ``waiting.ts`` of ``ui-contract``); every value is derived from a
:class:`RunFold` or from the files the case commands write under ``.yose/cases``.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from yosefactory.serve.sources import RUN_ID, Row, num, text

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from yosefactory.serve.fold import RunFold

__all__ = ["cases", "lanes", "license_of", "loop", "stages", "trial", "wait"]


def _label(node: str) -> str:
    return node.replace("_", " ").replace("-", " ").capitalize()


def _stage_state(fold: RunFold, name: str, state: str) -> str:
    seen = fold.stages[name]
    if seen.since is not None and state in ("running", "hold"):
        return "running"
    if seen.last_ok is True:
        return "done"
    if seen.last_ok is False:
        return "failed" if fold.failed_node == name or state in ("failed", "stuck") else "back"
    return "skipped" if seen.skipped else "pending"  # skipped: off the branch the run took, it never ran


def stages(fold: RunFold, state: str, now: float, *, asks: bool = False) -> list[Row]:
    """The contract's ``Stage[]``: the plan's nodes in order, then any node that ran without being in the recorded plan."""
    order = [*fold.steps, *(name for name in fold.stages if name not in fold.steps)]
    out: list[Row] = []
    for name in order:
        seen = fold.stages.get(name)
        row: Row = {"id": name, "label": _label(name), "state": "pending", "attempts": seen.attempts if seen else 0}
        if seen is not None:
            row["state"] = _stage_state(fold, name, state)
            ms = seen.ms + ((now - seen.since) * 1000 if seen.since is not None and row["state"] == "running" else 0)
            if ms:
                row["ms"] = round(ms)
            if seen.cost is not None:
                row["cost"] = seen.cost
            if seen.fails:
                row["fails"] = seen.fails
        if fold.wait and fold.wait[0] == name:
            row["note"] = "waiting for your answer" if asks else "waiting for quota"
        out.append(row)
    return out


def wait(fold: RunFold, state: str, plan: str) -> Row | None:
    """The contract's ``QuotaWait`` for a run its runner ended as waiting; the caller leaves out runs that wait for the owner."""
    if fold.result != "waiting" or fold.wait is None or state != "hold":
        return None
    return {"run": fold.run, "wakeAt": fold.wait[1], "plan": plan or "?", "node": fold.wait[0]}


def trial(fold: RunFold | None, run_id: str, number: int, state: str) -> Row:
    """The compare cube's ``Trial`` for one trial of a case. A trial with no run on disk yet is all unknowns."""
    out: Row = {
        "id": run_id,
        "n": number,
        "workflow": "?",
        "outcome": {"done": "landed", "running": "running", "hold": "running"}.get(state, "failed"),
        "sec": 0,
        "costUsd": None,
        "freshTokens": None,
        "failedCommands": 0,
        "attempts": 0,
        "stages": [],
    }
    if fold is None:
        return out
    if fold.result == "stopped":
        out["outcome"] = "stopped"
    rows: list[Row] = []
    for name, seen in fold.stages.items():
        how = "ok" if seen.last_ok and not seen.fails else "retried" if seen.last_ok else "failed" if seen.last_ok is False else "skipped"
        rows.append({"name": _label(name), "state": how, "sec": round(seen.ms / 1000)})
    workflow = fold.workflow.rsplit("/", 1)[-1].removesuffix(".yaml") if fold.workflow else "?"
    out |= {
        "workflow": workflow,
        "sec": round((fold.last_at or 0.0) - (fold.started_at or 0.0)),
        "costUsd": fold.cost_usd,
        "freshTokens": fold.tokens["input"],
        "failedCommands": fold.failed,
        "attempts": max((seen.attempts for seen in fold.stages.values()), default=0),
        "stages": rows,
    }
    if fold.failed_node:
        out["failedAt"] = _label(fold.failed_node)
    return out


def cases(root: Path, runs: Mapping[str, RunFold], states: Mapping[str, str]) -> list[Row]:
    """Every captured case that has at least one trial: ``{caseId, title, trials: Trial[]}``, trials in their numbered order.

    The UI builds its ``Compare`` from any two trials of one case; which two is the owner's choice, not the server's.
    """
    out: list[Row] = []
    for folder in sorted(root.glob("*/case.json")) if root.is_dir() else ():
        frozen = _json(folder)
        trials: list[Row] = []
        records = (path for path in (folder.parent / "trials").glob("*.json") if path.stem.isdecimal())
        for path in sorted(records, key=lambda path: int(path.stem)):
            number = int(path.stem)
            run_id = f"case-{folder.parent.name}-t{number:03d}"  # case.run_id
            if RUN_ID.fullmatch(run_id):
                trials.append(trial(runs.get(run_id), run_id, number, states.get(run_id, "")))
        if trials:
            title = text(frozen, "task").strip().splitlines()[0][:80] if text(frozen, "task").strip() else folder.parent.name
            out.append({"caseId": folder.parent.name, "title": title, "trials": trials})
    return out


def loop(path: Path) -> Row | None:
    """The always-on loop's own status file (``{tripped, tickets: [...]}``, written with an atomic rename), as it is; ``None``
    when no loop has run here."""
    found = _json(path)
    return found if isinstance(found.get("tickets"), list) else None


def _json(path: Path) -> Row:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def license_of(usage: Sequence[Row], run: str) -> str:
    """The license the run's newest agent launch drew on, from the usage ledger; empty when it launched none."""
    return next((text(r, "license") for r in reversed(usage) if r.get("run") == run), "")


def lanes(usage: Sequence[Row], holders: Mapping[str, str], runs: Mapping[str, Row], now: float, retry_unknown_s: float) -> list[Row]:
    """One ``CapacityLane`` per license in the usage ledger. The ledger holds no used percentage, so those stay unknown."""
    newest: dict[str, Row] = {}
    for row in usage:
        if name := text(row, "license"):
            newest[name] = row
    out: list[Row] = []
    for name, row in newest.items():
        until = _locked_until(row, now, retry_unknown_s)
        mine = {r for r in runs if license_of(usage, r) == name}
        lane: Row = {
            "id": name,
            "name": name,
            "model": text(row, "model"),
            "state": "locked" if until else "ok",
            "windowPct": 100 if until else None,
            "weekPct": None,
            "slots": sorted(slot for slot, run in holders.items() if run in mine),
            "running": sorted(r for r in mine if runs[r]["state"] == "running"),
            "waiting": sorted(r for r in mine if runs[r]["state"] == "hold"),
            "statusAt": num(row, "at"),
        }
        if until:
            lane |= {"lockedUntil": until, "resetsAt": until, "windowLabel": text(row, "window").replace("_", " ")}
        out.append(lane)
    return out


def _locked_until(row: Row, now: float, retry_unknown_s: float) -> float | None:
    """When the license opens again, if its newest launch was refused for an exhausted window; else ``None``."""
    if row.get("exhaustion") not in ("window_exhausted", "credit_exhausted"):
        return None
    until = num(row, "resets_at") or (num(row, "at") or now) + retry_unknown_s
    return until if until > now else None
