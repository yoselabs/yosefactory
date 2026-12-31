from __future__ import annotations

import re
from typing import TYPE_CHECKING

from yosefactory.serve.sources import Row, text

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from yosefactory.serve.fold import RunFold

__all__ = ["MIN_HISTORY", "baseline", "can", "contract_warning", "doing", "harness_of", "mark", "run_line", "split_task", "stop_cost"]

MIN_HISTORY = 5


_TASK_PREFIX = re.compile(r"^(F-\d{8}-[0-9a-f]{4})/(T\d+):\s*")
_TITLE_MAX = 100


def split_task(task: str) -> tuple[str, Row]:
    """Return the task's first line as a clean title, cut at a word, and the feature and subtask ids when it begins with them."""
    first = " ".join(task.strip().splitlines()[0].split()) if task.strip() else ""
    ids: Row = {}
    if found := _TASK_PREFIX.match(first):
        ids = {"feature": found.group(1), "subtask": found.group(2)}
        first = first[found.end() :]
    if len(first) > _TITLE_MAX:
        first = first[:_TITLE_MAX].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"
    return first, ids


_HARNESS_WORDS = (("claude", ("claude", "opus", "sonnet", "haiku")), ("codex", ("gpt", "codex", "o3", "o4")))


def harness_of(model: str) -> str:
    """Name the harness a model name belongs to when the ledger has not said; a question mark when it cannot tell."""
    low = model.lower()
    return next((name for name, words in _HARNESS_WORDS if any(low.startswith(w) or f"-{w}" in low for w in words)), "?")


def _label(node: str) -> str:
    return node.replace("_", " ").replace("-", " ").capitalize()


def _active(fold: RunFold) -> float | None:
    known = [use["activeSec"] for use in fold.uses if isinstance(use["activeSec"], float)]
    return sum(known) if known else None


def _usual(values: Sequence[float]) -> Row:
    ordered = sorted(values)
    return {"p50": ordered[len(ordered) // 2], "p90": ordered[min(len(ordered) - 1, (len(ordered) * 9) // 10)]}


def baseline(fold: RunFold, others: Iterable[RunFold]) -> Row | None:
    same = [
        o
        for o in others
        if o.run != fold.run and o.result == "done" and (o.plan_name, o.plan_version) == (fold.plan_name, fold.plan_version)
    ]
    if not fold.plan_name or len(same) < MIN_HISTORY:
        return None
    run: Row = {}
    seconds = [value for o in same if (value := _active(o)) is not None]
    tokens = [value for o in same if (value := o.tokens["input"]) is not None]
    costs = [o.cost_usd for o in same if o.cost_usd is not None]
    for key, values in (("activeSec", seconds), ("freshTokens", tokens), ("costUsd", costs)):
        if len(values) >= MIN_HISTORY:
            run[key] = _usual(values)
    if not run:
        return None
    out: Row = {"basis": "version", "n": len(same), "run": run, "stages": {}}
    if fold.plan_version is not None:
        out["fromVersion"] = fold.plan_version
    return out


def _work(fold: RunFold) -> float | None:
    """Add what the run actually processed new: uncached input, cache writes and output."""
    parts = [fold.tokens["input"], fold.tokens["cacheCreate"], fold.tokens["output"]]
    known = [p for p in parts if p is not None]
    return sum(known) if known else None


def _stop(fold: RunFold, state: str, *, asks: bool) -> str:
    found = [
        (state == "done", "landed"),
        (fold.result == "stopped", "stopped"),
        (state in {"failed", "stuck"}, "failed"),
        (asks, "answer"),
        (fold.result == "waiting", "quota"),
        (state == "ready", "queue"),
        (not fold.node and not fold.uses, "setup"),
    ]
    return next((stop for hit, stop in found if hit), "stage")


def _position(fold: RunFold, state: str, health: str, now: float, *, asks: bool) -> Row:
    stage = fold.node or (fold.wait[0] if fold.wait else "") or fold.failed_node
    stop = _stop(fold, state, asks=asks)
    since = fold.ended_at if fold.result else fold.node_since or fold.slot_at or fold.started_at
    out: Row = {
        "stop": stop,
        "attempt": next((int(u["attempt"]) for u in reversed(fold.uses) if u["stage"] == stage and isinstance(u["attempt"], int)), 0)
        or (fold.stages[stage].attempts if stage in fold.stages else 0),
        "since": since or now,
        "wentBack": fold.went_back,
        "done": [str(use["stage"]) for use in fold.uses if use["state"] == "ok"],
    }
    if stage:
        out["stage"] = stage
    if stop == "failed":
        out["failed"] = True
    if stop in {"answer", "quota"}:
        out["waitsOn"] = "your answer" if stop == "answer" else "quota"
    elif health == "stuck":
        out["waitsOn"] = "no activity"
    return out


def can(fold: RunFold, state: str, *, live: bool) -> list[str]:
    if live:
        return ["stop"]
    return [] if state == "done" and fold.result == "done" else ["retry"]


def doing(fold: RunFold, state: str, now: float) -> Row | None:
    if fold.result or state not in {"running", "hold"}:
        return None
    if state == "hold":
        out: Row = {"now": "waiting for your answer"}
    elif fold.running:
        out = {"now": f"running `{fold.running[0][:120]}`", "since": fold.running[1]}
    elif fold.node:
        out = {
            "now": f"{_label(fold.node)}, attempt {fold.attempt}" if fold.attempt > 1 else _label(fold.node),
            "since": fold.node_since or now,
        }
    else:
        out = {"now": "starting"}
    if fold.said is not None:
        out |= {"said": fold.said[0], "saidAt": fold.said[1]}
    return out


def stop_cost(fold: RunFold, state: str) -> Row | None:
    if fold.result or state not in {"running", "hold"}:
        return None
    done = [str(use["stage"]) for use in fold.uses if use["state"] == "ok"]
    keeps = [
        f"the {len(done)} finished step{'s' if len(done) != 1 else ''} ({', '.join(done)}), recorded in the journal" if done else "",
        "the slot and the files in it, as they are now",
        f"what was spent so far (${fold.cost_usd:.2f})" if fold.cost_usd is not None else "",
        "the ability to retry: the run continues from the first unfinished step",
    ]
    loses = [
        f"the step in progress ({_label(fold.node)}, attempt {fold.attempt or 1}): it is not recorded and starts over on a retry"
        if fold.node
        else "",
        "any command still running: its process group is killed",
        "your open question: it stays asked but nothing is waiting on it" if state == "hold" else "",
    ]
    return {"keeps": [k for k in keeps if k], "loses": [x for x in loses if x]}


def run_line(fold: RunFold, view: Mapping[str, object], others: Iterable[RunFold], now: float) -> Row:
    state, asks = str(view["state"]), view["asks"] is True
    steps = fold.steps or list(fold.stages)
    name = fold.plan_name or (fold.workflow.rsplit("/", 1)[-1].removesuffix(".yaml") if fold.workflow else "?")
    line: Row = {
        "id": fold.run,
        "ticket": {"id": fold.run, "title": view["title"]},
        "mode": "pool",
        "workflow": {
            "name": name,
            "version": fold.plan_version if fold.plan_version is not None else 0,
            "isDefault": name == "default",
            "stages": [{"id": step, "label": _label(step)} for step in steps],
        },
        "position": _position(fold, state, str(view["health"]), now, asks=asks),
        "activeSec": _active(fold),
        "freshTokens": fold.tokens["input"],
        "workTokens": _work(fold),
        "costUsd": fold.cost_usd,
        "stagesUsed": [dict(use) for use in fold.uses],
        "waits": [
            {"kind": "answer" if asks and "to" not in wait else "quota", **{k: v for k, v in wait.items() if k != "node"}}
            for wait in fold.waits
        ],
        "warnings": view["warnings"],
    }
    line["can"] = can(fold, state, live=view["live"] is True)
    for key, value in (("doing", doing(fold, state, now)), ("stopCost", stop_cost(fold, state) if "stop" in line["can"] else None)):
        if value is not None:
            line[key] = value
    if view.get("pool"):
        line["pool"] = view["pool"]
    workflow = line["workflow"]
    if isinstance(workflow, dict):
        workflow |= {k: v for k, v in (("hash", fold.plan_digest), ("versionId", fold.plan_id)) if v}
    for key, value in (("slot", view["slot"]), ("plan", view["plan"]), ("model", fold.model), ("startedAt", fold.started_at)):
        if value:
            line[key] = value
    if fold.budget_usd is not None:
        line["cap"] = {"usd": fold.budget_usd}
    usual = baseline(fold, others)
    if usual is not None:
        line["baseline"] = usual
        expected = usual["run"].get("activeSec") if isinstance(usual["run"], dict) else None
        active = _active(fold) or 0.0
        if state == "running" and isinstance(expected, dict) and isinstance(expected.get("p50"), float):
            line["expectedEndAt"] = now + max(0.0, expected["p50"] - active)
    return line


_KINDS = {
    "repeat": "retry_loop",
    "tries": "retry_loop",
    "fail_streak": "same_failure",
    "tool_hung": "stuck",
    "node_time": "slow",
    "budget_low": "burn",
    "quota": "quota",
}
_BAD = frozenset({"tool_hung", "tries", "fail_streak"})
_UNITS = {"usd": "usd", "launches": "count", "licenses": "count", "tokens": "tokens", "sec": "sec", "s": "sec"}
RE_WARN_FACTOR = 1.5


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def contract_warning(w: Row) -> Row:
    code, wid = text(w, "code"), text(w, "id")
    preflight = wid.startswith("pre")
    bad = code in _BAD
    out: Row = {
        **w,
        "kind": "preflight" if preflight else _KINDS.get(code, code),
        "severity": "bad" if bad else "warn",
        "scope": "run" if text(w, "run") else "workflow" if preflight else "factory",
        "since": _number(w.get("at")) or 0.0,
        "text": text(w, "title"),
        "score": 2.0 if bad else 1.0,
        "evidence": [{"label": text(w, "detail")}] if text(w, "detail") else [],
        "actions": ["stop", "retry"] if text(w, "run") else [],
    }
    for key, source in (("value", "observed"), ("usual", "expected")):
        if (number := _number(w.get(source))) is not None:
            out[key] = number
    if (unit := _UNITS.get(text(w, "unit"))) and "value" in out:
        out["unit"] = unit
    if text(w, "node"):
        out["stage"] = text(w, "node")
    return out


def _reopened(warning: Row, said: Row) -> bool:
    if said.get("severity") == "warn" and warning.get("severity") == "bad":
        return True
    was, now = _number(said.get("value")), _number(warning.get("value"))
    return was is not None and now is not None and now >= was * RE_WARN_FACTOR


def mark(warnings: Sequence[Row], intents: Sequence[Row]) -> list[Row]:
    said: dict[str, Row] = {}
    for intent in intents:
        kind = text(intent, "kind")
        if kind in {"dismiss_warning", "confirm_warning"}:
            verdict = "expected" if kind == "dismiss_warning" else "real"
            row: Row = {"at": intent.get("at"), "verdict": verdict, "action": text(intent, "value")}
            shown = intent.get("shown")
            if isinstance(shown, dict):
                seen: Row = shown
                row |= {k: seen[k] for k in ("value", "severity") if k in seen}
            said[text(intent, "question")] = row
    return [
        {**w, "dismissed": said[text(w, "id")]} if text(w, "id") in said and not _reopened(w, said[text(w, "id")]) else dict(w)
        for w in warnings
    ]
