# ruff: noqa: E501, FBT001, PLR0917, C901, SIM102
"""Early warnings for troubled runs: a few, plain, and each says what it was compared with. Warnings inform; nothing here stops a run.

Two moments:

- :func:`preflight` reads a compiled workflow (and, if given, the routes, the usage ledger and past runs) *before* a run starts:
  a loop that can run too long, a program that is not installed, every license exhausted, a budget below what such runs usually cost.
- :func:`scan` reads one run's event lines *while it runs* (or after): a command repeated, failures in a row, a retry on its last
  attempt, spend near the budget or far above the usual, a node near its time limit, a context window filling up, a dead agent process.

What it does not warn about: silence. The read model (``serve.model.Thresholds``) already says "quiet" and "stuck" from the same files.
A check that needs a past to compare with (the usual cost, duration, output tokens) stays silent until three finished runs of that
workflow exist; unknown is never read as zero and never as a high number.

The shape of one warning is :class:`Warning_` (``to_dict``): a stable ``id`` (the same trouble has the same id on every scan, so a
UI can show it once and let it be dismissed), ``code``, ``level`` (``notice`` | ``warn``), ``run``, ``node``, ``at``, a one-line
``title``, a ``detail`` in plain words that names the comparison, and ``observed`` / ``expected`` / ``unit`` for a UI that wants to
draw it. Standard library only, so the read model and the CLI can both call it.

    python -m yosefactory.watch <repo> [--json] [--now EPOCH]
    python -m yosefactory.watch --preflight <workflow.yaml> [<repo>] [--budget USD]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from yosefactory import usage as usage_ledger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

__all__ = ["Baseline", "Limits", "NodeLimit", "Warning_", "baseline", "node_limits", "preflight", "scan", "scan_repo"]

type Row = dict[str, object]


class _Retry(Protocol):
    @property
    def stop_if_same(self) -> bool: ...


class _Node(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def kind(self) -> str: ...

    @property
    def timeout_s(self) -> int: ...

    @property
    def argv(self) -> tuple[str, ...]: ...

    @property
    def retry(self) -> _Retry | None: ...


class _Step(Protocol):
    @property
    def node(self) -> _Node: ...

    @property
    def back_to(self) -> str: ...

    @property
    def max_tries(self) -> int: ...


class _Plan(Protocol):
    """What this file reads of an ``any_workflow`` Plan."""

    @property
    def name(self) -> str: ...

    @property
    def steps(self) -> tuple[_Step, ...]: ...


class _License(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def harness(self) -> str: ...

    @property
    def exe(self) -> str: ...


class _Routes(Protocol):
    @property
    def licenses(self) -> tuple[_License, ...]: ...

    @property
    def retry_unknown_s(self) -> int: ...


@dataclass(frozen=True, slots=True)
class Limits:
    """Every number a warning is compared with, in one place. Each is a plain choice, not a measurement; change them freely."""

    repeat: int = 5  # the same command this many times in a row
    fail_streak: int = 6  # this many commands in a row that failed
    tool_hung_s: float = 900  # one command begun and not ended for this long
    node_share: float = 0.8  # an agent attempt that has used this share of its time limit
    unplanned_failures: int = 3  # with no plan to say the limit: a node that has failed this many times
    node_grace_s: float = 600  # past its time limit plus this, an attempt is a dead one, not a slow one
    abandoned_s: float = 6 * 3600  # a run with no line for this long is not live
    incident_gap_s: float = 60  # the same error line within this many seconds is one incident
    recent_s: float = 24 * 3600  # scan_repo skips runs whose newest line is older than this
    budget_share: float = 0.8  # spend at this share of the budget (over 1.0 is "over")
    usual_cost: float = 2.0  # spend at this many times the usual cost of this workflow
    usual_time: float = 2.5  # run time at this many times the usual
    usual_tokens: float = 2.0  # output tokens at this many times the usual
    context_share: float = 0.85  # the context window this full
    compactions: int = 2  # the context squeezed this many times
    trouble_count: int = 3  # harness errors, reconnects or rate limits ...
    trouble_window_s: float = 600  # ... inside this many seconds
    dead_quiet_s: float = 30  # an agent process gone and no event for this long
    history_min: int = 3  # finished runs needed before "usual" means anything
    max_agent_launches: int = 8  # preflight: worst-case agent launches in one run


@dataclass(frozen=True, slots=True)
class NodeLimit:
    timeout_s: float
    max_tries: int = 1


@dataclass(frozen=True, slots=True)
class Baseline:
    """What finished runs of one workflow usually cost: medians, and how many runs each rests on (``None`` = not known)."""

    n: int
    cost_usd: float | None = None
    seconds: float | None = None
    output_tokens: float | None = None


@dataclass(frozen=True, slots=True)
class Warning_:  # noqa: N801  # not ``Warning``: that is the builtin
    id: str
    code: str
    level: str  # notice | warn
    title: str
    detail: str
    run: str = ""
    node: str = ""
    at: float = 0.0
    observed: float | str | None = None
    expected: float | str | None = None
    unit: str = ""

    def to_dict(self) -> Row:
        return {
            "id": self.id, "code": self.code, "level": self.level, "run": self.run, "node": self.node, "at": self.at,
            "title": self.title, "detail": self.detail, "observed": self.observed, "expected": self.expected, "unit": self.unit,
        }  # fmt: skip


def _num(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _short(text: object, n: int = 70) -> str:
    one = " ".join(str(text).split())
    return one if len(one) <= n else one[: n - 1] + "…"


def _dur(seconds: float) -> str:
    s = int(seconds)
    if s < 120:
        return f"{s} s"
    if s < 7200:
        return f"{s // 60} min"
    return f"{s / 3600:.1f} h"


def _usd(x: float) -> str:
    return f"${x:.2f}"


def _at(e: Mapping[str, object]) -> float:
    return _num(e.get("at")) or 0.0


def _node(e: Mapping[str, object]) -> str:
    return str(e.get("node", ""))


def _attempt(e: Mapping[str, object]) -> str:
    return str(e.get("attempt", ""))


def _is(e: Mapping[str, object], type_: str, state: str = "") -> bool:
    return e.get("type") == type_ and (not state or e.get("state") == state)


def _segments(ev: Sequence[Row]) -> list[list[Row]]:
    """The lines of each ``yose run`` of this run id: a resume starts a new segment at its ``run start`` line."""
    out: list[list[Row]] = []
    for e in ev:
        if _is(e, "run", "start") or not out:
            out.append([])
        out[-1].append(e)
    return [s for s in out if any(_is(e, "run", "start") for e in s)] or out


def _seconds(segments: Sequence[Sequence[Row]], until: float) -> float | None:
    """Time the run was actually running: each segment from its start to its end (the last one to ``until`` if it has none)."""
    total, known = 0.0, False
    for seg in segments:
        begun = next((e for e in seg if _is(e, "run", "start")), None)
        if begun is None:
            continue
        end = next((e for e in reversed(seg) if _is(e, "run", "end")), None)
        total += max((_at(end) if end else until) - _at(begun), 0.0)
        known = True
    return total if known else None


# ---- while a run runs ---------------------------------------------------------------------------------------------------


def scan(
    run: str,
    events: Sequence[Mapping[str, object]],
    *,
    now: float,
    budget_usd: float | None = None,
    nodes: Mapping[str, NodeLimit] | None = None,
    usual: Baseline | None = None,
    limits: Limits = Limits(),
    alive: Callable[[int], bool] | None = None,
) -> list[Warning_]:
    """The warnings for one run, from its event lines in order. Pure: ``now`` and ``alive`` (is this pid running?) are passed in.

    A resumed run (``run start`` again) is judged on its newest segment for what is in flight, and on all segments for what was spent.
    ``budget_usd`` caps one agent attempt (``runner.py``); it is read from the newest ``run start`` line unless passed.
    ``nodes`` gives each node's time limit and tries from the compiled workflow.
    """
    ev = [e for e in events if isinstance(e, dict)]
    segs = _segments(ev)
    cur = segs[-1] if segs else []
    began = next((e for e in cur if _is(e, "run", "start")), None)
    if budget_usd is None and began is not None:
        budget_usd = _num(began.get("budget_usd"))
    ended = any(_is(e, "run", "end") for e in cur)
    newest = max((_at(e) for e in ev), default=0.0)
    live = not ended and now - newest <= limits.abandoned_s  # a run silent for hours is dead, not slow
    out: list[Warning_] = []
    out += _repeats(run, cur, limits)
    out += _tool_hung(run, cur, now, limits, live)
    out += _tries(run, ev, nodes or {}, limits)
    out += _node_time(run, cur, now, nodes or {}, limits, live)
    out += _spend(run, ev, segs, now if live else newest, budget_usd, usual, limits)
    out += _context(run, cur, limits, live)
    out += _harness(run, cur, now, limits)
    out += _dead_agent(run, cur, now, limits, live, alive)
    return sorted(out, key=lambda w: (w.level != "warn", w.at, w.id))


def _repeats(run: str, ev: Sequence[Row], limits: Limits) -> list[Warning_]:
    """Commands that finished (a command has an exit; a model's tool call such as an edit has none), newest last, within one attempt:
    the same command with the same result again and again, or failure after failure. Edits between the commands do not break a streak."""
    done = [e for e in ev if e.get("type") == "tool" and e.get("done") and e.get("exit") is not None]
    out: list[Warning_] = []
    if not done:
        return out
    last = done[-1]
    mine = [e for e in done if _node(e) == _node(last) and _attempt(e) == _attempt(last)]
    same = 0
    for e in reversed(mine):
        if e.get("text") != last.get("text") or (e.get("ok") is False) != (last.get("ok") is False):
            break
        same += 1
    if same >= limits.repeat:
        result = "failed every time" if last.get("ok") is False else "succeeded every time"
        out.append(Warning_(
            f"{run}:repeat:{_node(last)}:{_short(last.get('text'), 40)}", "repeat", "warn", f"Same command {same} times in a row",
            f"Node {_node(last) or '?'} ran `{_short(last.get('text'))}` {same} times in a row and it {result}. A run that is getting somewhere "
            f"changes what it runs or what it gets; more than {limits.repeat - 1} identical runs in a row looks like a loop.",
            run, _node(last), _at(last), same, limits.repeat - 1, "times",
        ))  # fmt: skip
    streak = 0
    for e in reversed(mine):
        if e.get("ok") is not False:
            break
        streak += 1
    if streak >= limits.fail_streak and not out:
        out.append(Warning_(
            f"{run}:fail_streak:{_node(last)}", "fail_streak", "warn", f"{streak} commands failed in a row",
            f"The last {streak} commands of node {_node(last) or '?'} all failed (the last was `{_short(last.get('text'))}`). "
            f"{limits.fail_streak} in a row is where a run is usually fighting its environment, not its task.",
            run, _node(last), _at(last), streak, limits.fail_streak - 1, "commands",
        ))  # fmt: skip
    return out


def _open_calls(ev: Sequence[Row]) -> dict[tuple[str, str, str], Row]:
    """Commands begun and not ended. An attempt that ended, or a node that started again, leaves none open."""
    open_: dict[tuple[str, str, str], Row] = {}
    for e in ev:
        kind = e.get("type")
        if kind == "tool":
            key = (_node(e), _attempt(e), str(e.get("id") if e.get("id") is not None else e.get("text")))
            if e.get("done"):
                open_.pop(key, None)
            else:
                open_[key] = e
        elif kind in ("end", "node") and (kind == "end" or e.get("state") in ("end", "waiting")):
            for key in [k for k in open_ if k[0] == _node(e) and k[1] == _attempt(e)]:
                del open_[key]
        elif kind in ("start", "node") and (kind == "start" or e.get("state") == "start"):
            for key in [k for k in open_ if k[0] == _node(e) and k[1] != _attempt(e)]:
                del open_[key]
    return open_


def _tool_hung(run: str, ev: Sequence[Row], now: float, limits: Limits, live: bool) -> list[Warning_]:
    if not live:
        return []
    out = []
    for (node, _, call), e in _open_calls(ev).items():
        at = _at(e)
        if at and now - at >= limits.tool_hung_s:
            out.append(Warning_(
                f"{run}:tool_hung:{node}:{call}", "tool_hung", "warn", "A command has not finished",
                f"`{_short(e.get('text'))}` in node {node or '?'} began {_dur(now - at)} ago and has not ended; "
                f"commands that matter here finish within {_dur(limits.tool_hung_s)}.",
                run, node, at, round(now - at), round(limits.tool_hung_s), "seconds",
            ))  # fmt: skip
    return out


def _tries(run: str, ev: Sequence[Row], nodes: Mapping[str, NodeLimit], limits: Limits) -> list[Warning_]:
    """A node that fails and sends the run back is counted by its failures (``node`` lines with ``ok`` false), as the runner counts them.
    Its limit is the workflow's ``max_tries`` for that gate; the run fails when the failures reach it."""
    failed: dict[str, int] = {}
    last_at: dict[str, float] = {}
    for e in ev:
        if _is(e, "node", "end") and e.get("ok") is False:
            failed[_node(e)] = failed.get(_node(e), 0) + 1
            last_at[_node(e)] = _at(e)
    out = []
    for node, n in sorted(failed.items()):
        cap = nodes[node].max_tries if node in nodes else None
        if cap is not None:
            if cap < 2 or n < cap - 1:
                continue
            why = (
                f"has failed {n} times and is allowed {cap} tries; one more failure ends the run"
                if n < cap
                else f"failed {n} times, all its {cap} tries"
            )
            expected: float = cap
        elif n >= limits.unplanned_failures:
            why = f"has failed {n} times (the workflow's limit is not known here; {limits.unplanned_failures} is a lot)"
            expected = limits.unplanned_failures - 1
        else:
            continue
        out.append(Warning_(
            f"{run}:tries:{node}", "tries", "warn", f"{node} keeps failing", f"Node {node} {why}.",
            run, node, last_at[node], n, expected, "failures",
        ))  # fmt: skip
    return out


def _node_time(run: str, ev: Sequence[Row], now: float, nodes: Mapping[str, NodeLimit], limits: Limits, live: bool) -> list[Warning_]:
    if not live:
        return []
    open_: dict[tuple[str, str], Row] = {}
    for e in ev:
        if e.get("type") == "start":
            open_[(_node(e), _attempt(e))] = e
        elif e.get("type") == "end":
            open_.pop((_node(e), _attempt(e)), None)
    out = []
    for (node, attempt), e in open_.items():
        cap = nodes.get(node)
        at = _at(e)
        if cap is None or not at or cap.timeout_s <= 0:
            continue
        used = now - at
        if limits.node_share * cap.timeout_s <= used <= cap.timeout_s + limits.node_grace_s:
            out.append(Warning_(
                f"{run}:node_time:{node}:{attempt}", "node_time", "warn", f"{node} is near its time limit",
                f"Attempt {attempt} of {node} has run {_dur(used)} of its {_dur(cap.timeout_s)} limit "
                f"({used / cap.timeout_s:.0%}); it is stopped at the limit and the work so far is lost to the next attempt.",
                run, node, at, round(used), round(cap.timeout_s), "seconds",
            ))  # fmt: skip
    return out


def _spend(
    run: str, ev: Sequence[Row], segs: Sequence[Sequence[Row]], until: float, budget: float | None, usual: Baseline | None, limits: Limits
) -> list[Warning_]:  # fmt: skip
    ends = [e for e in ev if e.get("type") == "end"]
    costs = [(e, c) for e in ends if (c := _num(e.get("cost_usd"))) is not None]
    spent = sum(c for _, c in costs) if costs else None
    partial = len(costs) < len(ends)
    floor = "at least " if partial else ""
    stamp = _at(ends[-1]) if ends else 0.0
    out: list[Warning_] = []
    if budget is not None and ends and not costs:
        out.append(Warning_(
            f"{run}:cost_blind", "cost_blind", "notice", "Spend is not reported",
            f"This run has a ${budget:.2f} budget, but none of its {len(ends)} finished agent attempts reported a cost, so the budget cannot be watched.",
            run, "", stamp, None, budget, "usd",
        ))  # fmt: skip
    if costs and budget and budget > 0:
        worst_e, worst = max(costs, key=lambda x: x[1])  # the budget caps one attempt, not the run
        where = f"{_node(worst_e)} attempt {_attempt(worst_e)}"
        if worst >= budget:
            out.append(Warning_(
                f"{run}:over_budget", "over_budget", "warn", "Over budget",
                f"{where} cost {_usd(worst)} against a {_usd(budget)} budget for one attempt ({worst / budget:.0%}).",
                run, _node(worst_e), _at(worst_e), round(worst, 4), budget, "usd",
            ))  # fmt: skip
        elif worst >= limits.budget_share * budget:
            out.append(Warning_(
                f"{run}:near_budget", "near_budget", "warn", "Close to the budget",
                f"{where} cost {_usd(worst)} of a {_usd(budget)} budget for one attempt ({worst / budget:.0%}); the warning starts at {limits.budget_share:.0%}.",
                run, _node(worst_e), _at(worst_e), round(worst, 4), budget, "usd",
            ))  # fmt: skip
    if usual is not None and usual.n >= limits.history_min:
        if spent is not None and usual.cost_usd and spent >= limits.usual_cost * usual.cost_usd:
            out.append(Warning_(
                f"{run}:cost_vs_usual", "cost_vs_usual", "warn", "Costs more than usual",
                f"{floor}{_usd(spent)} so far; the usual for this workflow is {_usd(usual.cost_usd)} (median of finished runs), "
                f"and the warning starts at {limits.usual_cost:g} times that.",
                run, "", stamp, round(spent, 4), round(usual.cost_usd, 4), "usd",
            ))  # fmt: skip
        ran = _seconds(segs, until)
        if ran is not None and usual.seconds and ran >= limits.usual_time * usual.seconds:
            out.append(Warning_(
                f"{run}:time_vs_usual", "time_vs_usual", "warn", "Takes longer than usual",
                f"{_dur(ran)} running (waits between resumes not counted); the usual is {_dur(usual.seconds)} (median of finished runs), "
                f"and the warning starts at {limits.usual_time:g} times that.",
                run, "", until, round(ran), round(usual.seconds), "seconds",
            ))  # fmt: skip
        toks = [o for e in ev if e.get("type") == "tokens" and (o := _num(e.get("output"))) is not None]
        if toks and usual.output_tokens and sum(toks) >= limits.usual_tokens * usual.output_tokens:
            out.append(Warning_(
                f"{run}:tokens_vs_usual", "tokens_vs_usual", "warn", "Writes more than usual",
                f"{sum(toks):,.0f} output tokens so far; the usual is {usual.output_tokens:,.0f} (median of finished runs), "
                f"and the warning starts at {limits.usual_tokens:g} times that.",
                run, "", until, round(sum(toks)), round(usual.output_tokens), "tokens",
            ))  # fmt: skip
    return out


def _context(run: str, ev: Sequence[Row], limits: Limits, live: bool) -> list[Warning_]:
    """The newest ``tokens`` line of each agent attempt still running."""
    if not live:
        return []
    running = {(_node(e), _attempt(e)) for e in ev if e.get("type") == "start"} - {
        (_node(e), _attempt(e)) for e in ev if e.get("type") == "end"
    }
    last: dict[tuple[str, str], Row] = {}
    for e in ev:
        if e.get("type") == "tokens" and _num(e.get("context")) is not None and (_node(e), _attempt(e)) in running:
            last[(_node(e), _attempt(e))] = e
    out = []
    for (node, _a), e in sorted(last.items()):
        used, window, squeezed = _num(e.get("context")), _num(e.get("window")), _num(e.get("compactions")) or 0
        if used is not None and window and used >= limits.context_share * window:
            out.append(Warning_(
                f"{run}:context:{node}", "context", "warn", f"{node}: context window nearly full",
                f"The agent holds {used:,.0f} of {window:,.0f} tokens ({used / window:.0%}); the warning starts at {limits.context_share:.0%}. "
                "Near the top it spends tokens summarising itself instead of working.",
                run, node, _at(e), round(used), round(window), "tokens",
            ))  # fmt: skip
        elif squeezed >= limits.compactions:
            out.append(Warning_(
                f"{run}:compactions:{node}", "compactions", "warn", f"{node}: context squeezed {squeezed:.0f} times",
                f"The agent has had to compact its context {squeezed:.0f} times; {limits.compactions} or more usually means the task is too big for one attempt.",
                run, node, _at(e), squeezed, limits.compactions - 1, "times",
            ))  # fmt: skip
    return out


def _harness(run: str, ev: Sequence[Row], now: float, limits: Limits) -> list[Warning_]:
    """Incidents, not lines: one network blip writes several reconnect lines in a row, and counts once."""
    bad = [e for e in ev if e.get("type") in ("error", "system") and not str(e.get("text", "")).startswith("no output")]
    incidents: list[Row] = []
    for e in bad:
        if incidents and incidents[-1].get("text") == e.get("text") and _at(e) - _at(incidents[-1]) <= limits.incident_gap_s:
            incidents[-1] = e
        else:
            incidents.append(e)
    recent = [e for e in incidents if now - _at(e) <= limits.trouble_window_s]
    if len(recent) < limits.trouble_count:
        return []
    sample = _short(recent[-1].get("detail") or recent[-1].get("text"), 60)
    return [Warning_(
        f"{run}:harness", "harness", "warn", "The agent keeps hitting errors",
        f"{len(recent)} separate errors, reconnects or rate limits in the last {_dur(limits.trouble_window_s)} (latest: {sample}); "
        f"{limits.trouble_count} inside that window is where a run is mostly waiting, not working.",
        run, _node(recent[-1]), _at(recent[-1]), len(recent), limits.trouble_count - 1, "incidents",
    )]  # fmt: skip


def _dead_agent(
    run: str, ev: Sequence[Row], now: float, limits: Limits, live: bool, alive: Callable[[int], bool] | None
) -> list[Warning_]:  # fmt: skip
    if not live or alive is None:
        return []
    open_: dict[tuple[str, str], Row] = {}
    for e in ev:
        if e.get("type") == "start":
            open_[(_node(e), _attempt(e))] = e
        elif e.get("type") == "end":
            open_.pop((_node(e), _attempt(e)), None)
    newest = max((_at(e) for e in ev), default=0.0)
    out = []
    for (node, attempt), e in open_.items():
        pid = e.get("pid")
        if isinstance(pid, int) and pid > 1 and now - newest >= limits.dead_quiet_s and not alive(pid):
            out.append(Warning_(
                f"{run}:dead_agent:{node}:{attempt}", "dead_agent", "warn", f"The agent of {node} is gone",
                f"Attempt {attempt} of {node} started process {pid}, which is no longer running, and nothing was written for "
                f"{_dur(now - newest)} (a live agent writes within {_dur(limits.dead_quiet_s)}). The run never recorded an end for it.",
                run, node, newest, round(now - newest), round(limits.dead_quiet_s), "seconds",
            ))  # fmt: skip
    return out


# ---- before a run starts ------------------------------------------------------------------------------------------------


def node_limits(plan: _Plan) -> dict[str, NodeLimit]:
    return {s.node.id: NodeLimit(float(s.node.timeout_s), s.max_tries) for s in plan.steps}


def worst_case(plan: _Plan) -> tuple[int, float]:
    """Agent launches and seconds inside node time limits for the longest run that still ends well: every gate fails until its last try.
    Failures are counted per node, as the runner counts them, so two gates sending the run back to one agent add up."""
    steps = list(plan.steps)
    index = {s.node.id: i for i, s in enumerate(steps)}
    failures: dict[str, int] = {}
    launches, seconds, i, guard = 0, 0.0, 0, 0
    while i < len(steps) and guard < 10_000:
        guard += 1
        step = steps[i]
        if step.node.kind == "agent":
            launches += 1
        seconds += float(step.node.timeout_s)
        if step.back_to and step.back_to in index and failures.get(step.node.id, 0) < step.max_tries - 1:
            failures[step.node.id] = failures.get(step.node.id, 0) + 1
            i = index[step.back_to]
            continue
        i += 1
    return launches, seconds


def preflight(
    plan: _Plan,
    *,
    routes: _Routes | None = None,
    usage_rows: Iterable[Mapping[str, object]] = (),
    now: float | None = None,
    which: Callable[[str], str | None] = shutil.which,
    usual: Baseline | None = None,
    budget_usd: float | None = None,
    limits: Limits = Limits(),
) -> list[Warning_]:
    """What is already wrong with a run that has not started. ``plan`` is a compiled ``any_workflow`` plan, ``routes`` a ``routing.Routes``."""
    now = time.time() if now is None else now
    name = plan.name
    out: list[Warning_] = []
    launches, seconds = worst_case(plan)
    if launches > limits.max_agent_launches:
        out.append(Warning_(
            f"preflight:{name}:loop_bound", "loop_bound", "warn", "This workflow can loop for a long time",
            f"If every gate fails until its last try, `{name}` launches the agent {launches} times (node time limits add up to {_dur(seconds)}). "
            f"The warning starts above {limits.max_agent_launches} launches.",
            observed=launches, expected=limits.max_agent_launches, unit="launches",
        ))  # fmt: skip
    for step in plan.steps:
        node = step.node
        if node.kind in ("tool", "gate") and node.argv and not node.argv[0].startswith("{"):
            if which(node.argv[0]) is None:
                out.append(Warning_(
                    f"preflight:{name}:missing:{node.argv[0]}", "missing_tool", "warn", f"`{node.argv[0]}` is not installed",
                    f"Node {node.id} runs `{node.argv[0]}`, which is not on this machine's PATH; the run would fail at that node, after the earlier ones have spent time.",
                    node=node.id, observed=node.argv[0], expected="on PATH",
                ))  # fmt: skip
        if node.kind == "gate" and node.retry is not None and not node.retry.stop_if_same:
            out.append(Warning_(
                f"preflight:{name}:retry_blind:{node.id}", "retry_blind", "notice", f"{node.id} retries even on an identical failure",
                f"Gate {node.id} may retry up to {step.max_tries} times without stopping when the failure repeats unchanged; the other gates stop on a repeat.",
                node=node.id,
            ))  # fmt: skip
    if routes is not None and any(s.node.kind == "agent" for s in plan.steps):
        lics = list(routes.licenses)
        absent = [lic.name for lic in lics if which(lic.exe or lic.harness) is None]
        if absent and len(absent) == len(lics):
            out.append(Warning_(
                f"preflight:{name}:no_agent", "missing_tool", "warn", "No agent program is installed",
                f"None of the licenses ({', '.join(absent)}) has its program on PATH, so no agent node can start.",
                observed="none", expected="one license", unit="",
            ))  # fmt: skip
        elif absent:
            out.append(Warning_(
                f"preflight:{name}:agent_missing:{','.join(absent)}", "missing_tool", "notice", f"{', '.join(absent)}: program not installed",
                f"Licenses {', '.join(absent)} are listed in the routes but their program is not on PATH; runs fall to the others.",
                observed=len(absent), expected=0,
            ))  # fmt: skip
        closed = usage_ledger.blocked(list(usage_rows), now, routes.retry_unknown_s)
        shut = {lic.name: max((u for k, u in closed.items() if k == lic.name or k.startswith(lic.name + "/")), default=0.0) for lic in lics}
        shut = {k: v for k, v in shut.items() if v > now}
        if shut and len(shut) == len(lics):
            soon = min(shut.values())
            out.append(Warning_(
                f"preflight:{name}:quota", "quota", "warn", "Every license is out of quota",
                f"All {len(lics)} licenses report an exhausted window; the first opens again in {_dur(soon - now)}. An agent node would wait until then.",
                at=now, observed=len(shut), expected=0, unit="licenses",
            ))  # fmt: skip
        elif shut:
            out.append(Warning_(
                f"preflight:{name}:quota:{','.join(sorted(shut))}", "quota", "notice", f"{', '.join(sorted(shut))}: out of quota",
                f"License {', '.join(sorted(shut))} is exhausted for now (until {_dur(max(shut.values()) - now)} from now); runs use the other licenses and lose that one's warm cache.",
                at=now, observed=len(shut), expected=0, unit="licenses",
            ))  # fmt: skip
    if budget_usd is not None and usual is not None and usual.n >= limits.history_min and usual.cost_usd and budget_usd < usual.cost_usd:
        out.append(Warning_(
            f"preflight:{name}:budget_low", "budget_low", "warn", "The budget is below what these runs cost",
            f"A {_usd(budget_usd)} budget; finished `{name}` runs usually cost {_usd(usual.cost_usd)} (median of {usual.n}), so this one is likely to hit its cap.",
            observed=budget_usd, expected=round(usual.cost_usd, 4), unit="usd",
        ))  # fmt: skip
    return sorted(out, key=lambda w: (w.level != "warn", w.id))


# ---- from the files -------------------------------------------------------------------------------------------------------


def _read(path: Path) -> list[Row]:
    rows: list[Row] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return rows
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue  # a torn last line: the writer is mid-append
        if isinstance(row, dict):
            rows.append(row)
    return rows


def baseline(runs: Mapping[str, Sequence[Row]], workflow: str, *, skip: str = "") -> Baseline:
    """Medians over the finished (``done``) runs of ``workflow``, by file name. A figure missing from any run is left out of that median."""
    costs: list[float] = []
    secs: list[float] = []
    outs: list[float] = []
    n = 0
    for run, ev in runs.items():
        segs = _segments([e for e in ev if isinstance(e, dict)])
        began = next((e for e in segs[-1] if _is(e, "run", "start")), None) if segs else None
        end = next((e for e in reversed(segs[-1]) if _is(e, "run", "end")), None) if segs else None
        if run == skip or began is None or end is None or end.get("result") != "done":
            continue
        if Path(str(began.get("workflow", ""))).name != Path(workflow).name:
            continue
        n += 1
        if (ran := _seconds(segs, _at(end))) is not None:
            secs.append(ran)
        agent_ends = [e for e in ev if e.get("type") == "end"]
        c = [x for e in agent_ends if (x := _num(e.get("cost_usd"))) is not None]
        if c and len(c) == len(agent_ends):  # a run with an unreported cost says nothing about what runs cost
            costs.append(sum(c))
        o = [x for e in ev if e.get("type") == "tokens" and (x := _num(e.get("output"))) is not None]
        if o:
            outs.append(sum(o))

    def med(xs: list[float]) -> float | None:
        return statistics.median(xs) if len(xs) >= Limits().history_min else None

    return Baseline(n, med(costs), med(secs), med(outs))


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def scan_repo(repo: Path, now: float | None = None, *, limits: Limits = Limits(), alive: Callable[[int], bool] | None = _pid_alive) -> Row:
    """Every run under ``<repo>/.yose/events``: ``{"warnings": [...], "by_run": {run: [...]}, "at": now}``. Reads files only."""
    now = time.time() if now is None else now
    events_dir = repo / ".yose" / "events"
    runs = {p.stem: _read(p) for p in sorted(events_dir.glob("*.jsonl"))} if events_dir.is_dir() else {}
    plans: dict[str, dict[str, NodeLimit]] = {}
    found: list[Warning_] = []
    for run, ev in runs.items():
        if ev and now - max(_at(e) for e in ev) > limits.recent_s:
            continue  # an old run, finished or dead, has nothing left to warn about
        began = next((e for e in reversed(ev) if e.get("type") == "run" and e.get("state") == "start"), None)
        wf = str(began.get("workflow", "")) if began else ""
        if wf and wf not in plans:
            plans[wf] = _plan_limits(wf)
        usual = baseline(runs, wf, skip=run) if wf else None
        found += scan(run, ev, now=now, nodes=plans.get(wf) or None, usual=usual, limits=limits, alive=alive)
    by_run: dict[str, list[Row]] = {}
    for w in found:
        by_run.setdefault(w.run, []).append(w.to_dict())
    return {"at": now, "warnings": [w.to_dict() for w in found], "by_run": by_run}


def _plan_limits(workflow: str) -> dict[str, NodeLimit]:
    try:
        import any_workflow  # noqa: PLC0415  # the plan is optional: without it only the flat checks run

        return node_limits(any_workflow.compile_plan(any_workflow.load(Path(workflow).read_text(encoding="utf-8"))))
    except Exception:  # noqa: BLE001  # a workflow that moved or no longer compiles must not stop the scan
        return {}


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m yosefactory.watch", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("repo", nargs="?", default=".")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--now", type=float)
    ap.add_argument("--preflight", metavar="WORKFLOW")
    ap.add_argument("--budget", type=float)
    args = ap.parse_args(argv)
    repo = Path(args.repo)
    if args.preflight:
        import any_workflow  # noqa: PLC0415

        from yosefactory.routing import DEFAULT, load_routes  # noqa: PLC0415

        plan = any_workflow.compile_plan(any_workflow.load(Path(args.preflight).read_text(encoding="utf-8")))
        routes_file = repo / ".yose" / "routes.toml"
        found = preflight(
            plan, routes=load_routes(routes_file) if routes_file.is_file() else DEFAULT,
            usage_rows=usage_ledger.read(repo / ".yose" / usage_ledger.LEDGER), now=args.now,
            usual=baseline({p.stem: _read(p) for p in (repo / ".yose" / "events").glob("*.jsonl")}, args.preflight),
            budget_usd=args.budget,
        )  # fmt: skip
        result: Row = {"warnings": [w.to_dict() for w in found]}
    else:
        result = scan_repo(repo, args.now)
    if args.json:
        json.dump(result, sys.stdout, indent=1)
        sys.stdout.write("\n")
    else:
        shown = result["warnings"] if isinstance(result["warnings"], list) else []
        for w in shown:
            sys.stdout.write(f"[{w['level']}] {w['run'] or 'preflight'} {w['title']}\n    {w['detail']}\n")
        if not shown:
            sys.stdout.write("no warnings\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
