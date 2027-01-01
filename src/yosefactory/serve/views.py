from __future__ import annotations

import json
import time
from operator import itemgetter
from typing import TYPE_CHECKING

from yosefactory import usage
from yosefactory.serve.sources import RUN_ID, Row, num, text

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from yosefactory.serve.fold import RunFold

__all__ = ["cases", "lanes", "license_of", "loop", "parked_runs", "spend", "stages", "trial", "wait", "with_codex", "with_configured"]


def _label(node: str) -> str:
    return node.replace("_", " ").replace("-", " ").capitalize()


def _stage_state(fold: RunFold, name: str, state: str) -> str:
    seen = fold.stages[name]
    if seen.since is not None and state in {"running", "hold"}:
        return "running"
    if seen.last_ok is True:
        return "done"
    if seen.last_ok is False:
        return "failed" if fold.failed_node == name or state in {"failed", "stuck"} else "back"
    return "skipped" if seen.skipped else "pending"


def stages(fold: RunFold, state: str, now: float, *, asks: bool = False) -> list[Row]:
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
    if fold.result != "waiting" or fold.wait is None or state != "hold":
        return None
    out: Row = {"run": fold.run, "wakeAt": fold.wait[1], "plan": plan or "?", "node": fold.wait[0]}
    if fold.wait_plans:
        out["plans"] = list(fold.wait_plans)
    return out


def trial(fold: RunFold | None, run_id: str, number: int, state: str) -> Row:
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
        "costUsd": fold.total_usd,
        "freshTokens": fold.tokens["input"],
        "failedCommands": fold.failed,
        "attempts": max((seen.attempts for seen in fold.stages.values()), default=0),
        "stages": rows,
    }
    if fold.failed_node:
        out["failedAt"] = _label(fold.failed_node)
    return out


def cases(root: Path, runs: Mapping[str, RunFold], states: Mapping[str, str]) -> list[Row]:
    out: list[Row] = []
    for folder in sorted(root.glob("*/case.json")) if root.is_dir() else ():
        frozen = _json(folder)
        trials: list[Row] = []
        records = (path for path in (folder.parent / "trials").glob("*.json") if path.stem.isdecimal())
        for path in sorted(records, key=lambda path: int(path.stem)):
            number = int(path.stem)
            run_id = f"case-{folder.parent.name}-t{number:03d}"
            if RUN_ID.fullmatch(run_id):
                trials.append(trial(runs.get(run_id), run_id, number, states.get(run_id, "")))
        if trials:
            title = text(frozen, "task").strip().splitlines()[0][:80] if text(frozen, "task").strip() else folder.parent.name
            out.append({"caseId": folder.parent.name, "title": title, "trials": trials})
    return out


def loop(path: Path) -> Row | None:
    found = _json(path)
    return found if isinstance(found.get("tickets"), list) else None


def parked_runs(path: Path) -> set[str]:
    found = loop(path)
    rows: list[object] = found["tickets"] if found and isinstance(found["tickets"], list) else []
    return {run for row in rows if isinstance(row, dict) and row.get("state") == "parked" and isinstance(run := row.get("run_id"), str)}


def _json(path: Path) -> Row:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def license_of(usage: Sequence[Row], run: str) -> str:
    return next((text(r, "license") for r in reversed(usage) if r.get("run") == run), "")


def lanes(usage_rows: Sequence[Row], holders: Mapping[str, str], runs: Mapping[str, Row], now: float, retry_unknown_s: float) -> list[Row]:
    closed = usage.blocked(usage_rows, now, int(retry_unknown_s))
    newest: dict[str, Row] = {}
    for row in usage_rows:
        if row.get("kind", "launch") == "launch" and (name := text(row, "license")):
            newest[name] = row
    out: list[Row] = []
    for name, row in newest.items():
        mine = {r for r in runs if license_of(usage_rows, r) == name}
        windows = _windows(usage_rows, closed, name)
        whole = next((w for w in windows if w["scope"] == "plan"), None)
        lane: Row = {
            "id": name,
            "name": name,
            "harness": text(row, "harness"),
            "model": text(row, "model"),
            "state": "locked" if whole else "ok",
            "windowPct": 100 if whole else None,
            "weekPct": None,
            "windows": windows,
            "meters": _meters(usage_rows, name, now),
            "slots": sorted(slot for slot, run in holders.items() if run in mine),
            "running": sorted(r for r in mine if runs[r]["state"] == "running"),
            "waiting": sorted(r for r in mine if runs[r]["state"] == "hold"),
            "statusAt": num(row, "at"),
        }
        if whole:
            lane |= {"lockedUntil": whole["resetsAt"], "resetsAt": whole["resetsAt"], "windowLabel": whole["label"]}
        out.append(lane)
    return out


def with_configured(lanes_: list[Row], configured: Sequence[Row]) -> list[Row]:
    have = {text(lane, "name") for lane in lanes_}
    return [*lanes_, *(_unused(c) for c in configured if text(c, "name") not in have)]


def _unused(found: Row) -> Row:
    name = text(found, "name")
    why = text(found, "unavailable")
    return {
        "id": name,
        "name": name,
        "harness": text(found, "harness"),
        "model": "",
        "state": "unavailable" if why else "ok",
        "windowPct": None,
        "weekPct": None,
        "windows": [],
        "meters": [],
        "slots": [],
        "running": [],
        "waiting": [],
        "statusAt": None,
        "unused": True,
        **({"note": why} if why else {"note": "not used on this machine yet"}),
    }


def spend(usage_rows: Sequence[Row], now: float) -> Row:
    began = _day_start(now)
    usd = 0.0
    priced = unpriced = work = unknown = 0
    for row in usage_rows:
        at = num(row, "at")
        if at is None or at < began:
            continue
        cost = num(row, "cost_usd")
        if cost is None:
            unpriced += 1
        else:
            usd += cost
            priced += 1
        parts = [num(row, k) for k in ("input", "cache_write", "output")]
        if row.get("usage_known") is False or all(p is None for p in parts):
            unknown += 1
        work += int(sum(p for p in parts if p is not None))
    return {
        "since": began,
        "usd": round(usd, 2),
        "launches": priced + unpriced,
        "unpriced": unpriced,
        "workTokens": work,
        "usageUnknown": unknown,
    }


def _day_start(now: float) -> float:
    local = time.localtime(now)
    return time.mktime((local.tm_year, local.tm_mon, local.tm_mday, 0, 0, 0, 0, 0, -1))


def _windows(usage_rows: Sequence[Row], closed: Mapping[str, float], name: str) -> list[Row]:
    out: list[Row] = []
    for key, until in sorted(closed.items(), key=itemgetter(1)):
        lic, _, model = key.partition("/")
        if lic != name:
            continue
        said: Row = next(
            (
                r
                for r in reversed(usage_rows)
                if text(r, "license") == lic and (not model or text(r, "model") == model) and r.get("exhaustion") not in {None, "none"}
            ),
            {},
        )
        label = text(said, "window").replace("_", " ") or ("credits" if text(said, "exhaustion") == "usage_credits" else "limit")
        window: Row = {"scope": "model" if model else "plan", "label": label, "resetsAt": until}
        if model:
            window["model"] = model
        out.append(window)
    return out


def _meters(usage_rows: Sequence[Row], name: str, now: float) -> list[Row]:
    seen: dict[str, Row] = {}
    for row in usage_rows:
        if text(row, "license") != name or not isinstance(row.get("limits"), list):
            continue
        limits: list[object] = row["limits"]
        for item in limits:
            if not isinstance(item, dict):
                continue
            entry: Row = item
            used, resets = num(entry, "used"), num(entry, "resets_at")
            if used is not None and (resets is None or resets > now):
                seen[text(entry, "window") or "limit"] = {
                    "window": text(entry, "window").replace("_", " ") or "limit",
                    "usedPct": round(used * 100, 1),
                    "at": num(row, "at"),
                    **({"resetsAt": resets} if resets is not None else {}),
                }
    return sorted(seen.values(), key=lambda m: str(m["window"]))


def _fresh(meter: Row, now: float) -> bool:
    resets = num(meter, "resetsAt")
    return resets is None or resets > now


def with_codex(lanes_: list[Row], codex: Sequence[Row], now: float) -> list[Row]:
    for lane in lanes_:
        if lane.get("harness") == "codex":
            lane["meters"] = [dict(m) for m in codex if _fresh(m, now)]
    return lanes_
