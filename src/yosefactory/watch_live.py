from __future__ import annotations

from dataclasses import dataclass
from operator import itemgetter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

from yosefactory.watch_base import (
    Baseline,
    Limits,
    NodeLimit,
    Row,
    RunWarning,
    _at,
    _attempt,
    _dur,
    _is,
    _node,
    _num,
    _seconds,
    _segments,
    _short,
    _usd,
)

_END_EVENT_KINDS = ("end", "node")
_END_STATES = ("end", "waiting")
_START_EVENT_KINDS = ("start", "node")
_ERROR_EVENT_KINDS = ("error", "system")

_DEFAULT_LIMITS = Limits()
_MIN_RETRY_ATTEMPTS = 2


@dataclass(frozen=True, slots=True)
class _Observation:
    run: str
    now: float
    limits: Limits
    live: bool


@dataclass(frozen=True, slots=True)
class ScanOptions:
    now: float
    budget_usd: float | None = None
    nodes: Mapping[str, NodeLimit] | None = None
    usual: Baseline | None = None
    limits: Limits = _DEFAULT_LIMITS
    alive: Callable[[int], bool] | None = None


def scan(
    run: str,
    events: Sequence[Mapping[str, object]],
    options: ScanOptions,
) -> list[RunWarning]:
    now, budget_usd, nodes, usual, limits, alive = (
        options.now,
        options.budget_usd,
        options.nodes,
        options.usual,
        options.limits,
        options.alive,
    )
    ev = [e for e in events if isinstance(e, dict)]
    segs = _segments(ev)
    cur = segs[-1] if segs else []
    began = next((e for e in cur if _is(e, "run", "start")), None)
    if budget_usd is None and began is not None:
        budget_usd = _num(began.get("budget_usd"))
    ended = any(_is(e, "run", "end") for e in cur)
    newest = max((_at(e) for e in ev), default=0.0)
    live = not ended and now - newest <= limits.abandoned_s
    out: list[RunWarning] = []
    out += _repeats(run, cur, limits)
    current = _Observation(run, now, limits, live)
    out += _tool_hung(current, cur)
    out += _tries(run, ev, nodes or {}, limits)
    out += _node_time(current, cur, nodes or {})
    out += _spend(_Observation(run, now if live else newest, limits, live), ev, segs, budget_usd, usual)
    out += _context(current, cur)
    out += _harness(run, cur, now, limits)
    out += _dead_agent(current, cur, alive)
    return sorted(out, key=lambda w: (w.level != "warn", w.at, w.id))


def _repeats(run: str, ev: Sequence[Row], limits: Limits) -> list[RunWarning]:
    done = [e for e in ev if e.get("type") == "tool" and e.get("done") and e.get("exit") is not None]
    out: list[RunWarning] = []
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
        out.append(
            RunWarning(
                f"{run}:repeat:{_node(last)}:{_short(last.get('text'), 40)}",
                "repeat",
                "warn",
                f"Same command {same} times in a row",
                f"Node {_node(last) or '?'} ran `{_short(last.get('text'))}` {same} times in a row and "
                f"it {result}. A run that is getting somewhere "
                f"changes what it runs or what it gets; more than {limits.repeat - 1} identical runs in a row looks like a loop.",
                run,
                _node(last),
                _at(last),
                same,
                limits.repeat - 1,
                "times",
            )
        )
    streak = 0
    for e in reversed(mine):
        if e.get("ok") is not False:
            break
        streak += 1
    if streak >= limits.fail_streak and not out:
        out.append(
            RunWarning(
                f"{run}:fail_streak:{_node(last)}",
                "fail_streak",
                "warn",
                f"{streak} commands failed in a row",
                f"The last {streak} commands of node {_node(last) or '?'} all failed (the last was `{_short(last.get('text'))}`). "
                f"{limits.fail_streak} in a row is where a run is usually fighting its environment, not its task.",
                run,
                _node(last),
                _at(last),
                streak,
                limits.fail_streak - 1,
                "commands",
            )
        )
    return out


def _open_calls(ev: Sequence[Row]) -> dict[tuple[str, str, str], Row]:
    open_: dict[tuple[str, str, str], Row] = {}
    for e in ev:
        kind = e.get("type")
        if kind == "tool":
            key = (_node(e), _attempt(e), str(e.get("id") if e.get("id") is not None else e.get("text")))
            if e.get("done"):
                open_.pop(key, None)
            else:
                open_[key] = e
        elif kind in _END_EVENT_KINDS and (kind == "end" or e.get("state") in _END_STATES):
            for key in [k for k in open_ if k[0] == _node(e) and k[1] == _attempt(e)]:
                del open_[key]
        elif kind in _START_EVENT_KINDS and (kind == "start" or e.get("state") == "start"):
            for key in [k for k in open_ if k[0] == _node(e) and k[1] != _attempt(e)]:
                del open_[key]
    return open_


def _tool_hung(current: _Observation, ev: Sequence[Row]) -> list[RunWarning]:
    run, now, limits, live = current.run, current.now, current.limits, current.live
    if not live:
        return []
    out = []
    for (node, _, call), e in _open_calls(ev).items():
        at = _at(e)
        if at and now - at >= limits.tool_hung_s:
            out.append(
                RunWarning(
                    f"{run}:tool_hung:{node}:{call}",
                    "tool_hung",
                    "warn",
                    "A command has not finished",
                    f"`{_short(e.get('text'))}` in node {node or '?'} began {_dur(now - at)} ago and has not ended; "
                    f"commands that matter here finish within {_dur(limits.tool_hung_s)}.",
                    run,
                    node,
                    at,
                    round(now - at),
                    round(limits.tool_hung_s),
                    "seconds",
                )
            )
    return out


def _tries(run: str, ev: Sequence[Row], nodes: Mapping[str, NodeLimit], limits: Limits) -> list[RunWarning]:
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
            if cap < _MIN_RETRY_ATTEMPTS or n < cap - 1:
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
        out.append(
            RunWarning(
                f"{run}:tries:{node}",
                "tries",
                "warn",
                f"{node} keeps failing",
                f"Node {node} {why}.",
                run,
                node,
                last_at[node],
                n,
                expected,
                "failures",
            )
        )
    return out


def _node_time(current: _Observation, ev: Sequence[Row], nodes: Mapping[str, NodeLimit]) -> list[RunWarning]:
    run, now, limits, live = current.run, current.now, current.limits, current.live
    if not live:
        return []
    open_: dict[tuple[str, str], Row] = {}
    for e in ev:
        if e.get("type") == "start":
            open_[_node(e), _attempt(e)] = e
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
            out.append(
                RunWarning(
                    f"{run}:node_time:{node}:{attempt}",
                    "node_time",
                    "warn",
                    f"{node} is near its time limit",
                    f"Attempt {attempt} of {node} has run {_dur(used)} of its {_dur(cap.timeout_s)} limit "
                    f"({used / cap.timeout_s:.0%}); it is stopped at the limit and the work so far is lost to the next attempt.",
                    run,
                    node,
                    at,
                    round(used),
                    round(cap.timeout_s),
                    "seconds",
                )
            )
    return out


def _spend(
    current: _Observation, ev: Sequence[Row], segs: Sequence[Sequence[Row]], budget: float | None, usual: Baseline | None
) -> list[RunWarning]:
    run, until, limits = current.run, current.now, current.limits
    ends = [e for e in ev if e.get("type") == "end"]
    costs = [(e, c) for e in ends if (c := _num(e.get("cost_usd"))) is not None]
    spent = sum(c for _, c in costs) if costs else None
    partial = len(costs) < len(ends)
    floor = "at least " if partial else ""
    stamp = _at(ends[-1]) if ends else 0.0
    out: list[RunWarning] = []
    if budget is not None and ends and not costs:
        out.append(
            RunWarning(
                f"{run}:cost_blind",
                "cost_blind",
                "notice",
                "Spend is not reported",
                f"This run has a ${budget:.2f} budget, but none of its {len(ends)} finished agent "
                f"attempts reported a cost, so the budget cannot be watched.",
                run,
                "",
                stamp,
                None,
                budget,
                "usd",
            )
        )
    if costs and budget and budget > 0:
        worst_e, worst = max(costs, key=itemgetter(1))
        where = f"{_node(worst_e)} attempt {_attempt(worst_e)}"
        if worst >= budget:
            out.append(
                RunWarning(
                    f"{run}:over_budget",
                    "over_budget",
                    "warn",
                    "Over budget",
                    f"{where} cost {_usd(worst)} against a {_usd(budget)} budget for one attempt ({worst / budget:.0%}).",
                    run,
                    _node(worst_e),
                    _at(worst_e),
                    round(worst, 4),
                    budget,
                    "usd",
                )
            )
        elif worst >= limits.budget_share * budget:
            out.append(
                RunWarning(
                    f"{run}:near_budget",
                    "near_budget",
                    "warn",
                    "Close to the budget",
                    f"{where} cost {_usd(worst)} of a {_usd(budget)} budget for one attempt "
                    f"({worst / budget:.0%}); the warning starts at {limits.budget_share:.0%}.",
                    run,
                    _node(worst_e),
                    _at(worst_e),
                    round(worst, 4),
                    budget,
                    "usd",
                )
            )
    if usual is not None and usual.n >= limits.history_min:
        if spent is not None and usual.cost_usd and spent >= limits.usual_cost * usual.cost_usd:
            out.append(
                RunWarning(
                    f"{run}:cost_vs_usual",
                    "cost_vs_usual",
                    "warn",
                    "Costs more than usual",
                    f"{floor}{_usd(spent)} so far; the usual for this workflow is {_usd(usual.cost_usd)} (median of finished runs), "
                    f"and the warning starts at {limits.usual_cost:g} times that.",
                    run,
                    "",
                    stamp,
                    round(spent, 4),
                    round(usual.cost_usd, 4),
                    "usd",
                )
            )
        ran = _seconds(segs, until)
        if ran is not None and usual.seconds and ran >= limits.usual_time * usual.seconds:
            out.append(
                RunWarning(
                    f"{run}:time_vs_usual",
                    "time_vs_usual",
                    "warn",
                    "Takes longer than usual",
                    f"{_dur(ran)} running (waits between resumes not counted); the usual is "
                    f"{_dur(usual.seconds)} (median of finished runs), "
                    f"and the warning starts at {limits.usual_time:g} times that.",
                    run,
                    "",
                    until,
                    round(ran),
                    round(usual.seconds),
                    "seconds",
                )
            )
        toks = [o for e in ev if e.get("type") == "tokens" and (o := _num(e.get("output"))) is not None]
        if toks and usual.output_tokens and sum(toks) >= limits.usual_tokens * usual.output_tokens:
            out.append(
                RunWarning(
                    f"{run}:tokens_vs_usual",
                    "tokens_vs_usual",
                    "warn",
                    "Writes more than usual",
                    f"{sum(toks):,.0f} output tokens so far; the usual is {usual.output_tokens:,.0f} (median of finished runs), "
                    f"and the warning starts at {limits.usual_tokens:g} times that.",
                    run,
                    "",
                    until,
                    round(sum(toks)),
                    round(usual.output_tokens),
                    "tokens",
                )
            )
    return out


def _context(current: _Observation, ev: Sequence[Row]) -> list[RunWarning]:
    run, limits, live = current.run, current.limits, current.live
    if not live:
        return []
    running = {(_node(e), _attempt(e)) for e in ev if e.get("type") == "start"} - {
        (_node(e), _attempt(e)) for e in ev if e.get("type") == "end"
    }
    last: dict[tuple[str, str], Row] = {}
    for e in ev:
        if e.get("type") == "tokens" and _num(e.get("context")) is not None and (_node(e), _attempt(e)) in running:
            last[_node(e), _attempt(e)] = e
    out = []
    for (node, _a), e in sorted(last.items()):
        used, window, squeezed = _num(e.get("context")), _num(e.get("window")), _num(e.get("compactions")) or 0
        if used is not None and window and used >= limits.context_share * window:
            out.append(
                RunWarning(
                    f"{run}:context:{node}",
                    "context",
                    "warn",
                    f"{node}: context window nearly full",
                    f"The agent holds {used:,.0f} of {window:,.0f} tokens ({used / window:.0%}); the "
                    f"warning starts at {limits.context_share:.0%}. "
                    "Near the top it spends tokens summarising itself instead of working.",
                    run,
                    node,
                    _at(e),
                    round(used),
                    round(window),
                    "tokens",
                )
            )
        elif squeezed >= limits.compactions:
            out.append(
                RunWarning(
                    f"{run}:compactions:{node}",
                    "compactions",
                    "warn",
                    f"{node}: context squeezed {squeezed:.0f} times",
                    f"The agent has had to compact its context {squeezed:.0f} times; {limits.compactions} "
                    f"or more usually means the task is too big for one attempt.",
                    run,
                    node,
                    _at(e),
                    squeezed,
                    limits.compactions - 1,
                    "times",
                )
            )
    return out


def _harness(run: str, ev: Sequence[Row], now: float, limits: Limits) -> list[RunWarning]:
    bad = [e for e in ev if e.get("type") in _ERROR_EVENT_KINDS and not str(e.get("text", "")).startswith("no output")]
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
    return [
        RunWarning(
            f"{run}:harness",
            "harness",
            "warn",
            "The agent keeps hitting errors",
            f"{len(recent)} separate errors, reconnects or rate limits in the last {_dur(limits.trouble_window_s)} (latest: {sample}); "
            f"{limits.trouble_count} inside that window is where a run is mostly waiting, not working.",
            run,
            _node(recent[-1]),
            _at(recent[-1]),
            len(recent),
            limits.trouble_count - 1,
            "incidents",
        )
    ]


def _dead_agent(current: _Observation, ev: Sequence[Row], alive: Callable[[int], bool] | None) -> list[RunWarning]:
    run, now, limits, live = current.run, current.now, current.limits, current.live
    if not live or alive is None:
        return []
    open_: dict[tuple[str, str], Row] = {}
    for e in ev:
        if e.get("type") == "start":
            open_[_node(e), _attempt(e)] = e
        elif e.get("type") == "end":
            open_.pop((_node(e), _attempt(e)), None)
    newest = max((_at(e) for e in ev), default=0.0)
    out = []
    for (node, attempt), e in open_.items():
        pid = e.get("pid")
        if isinstance(pid, int) and pid > 1 and now - newest >= limits.dead_quiet_s and not alive(pid):
            out.append(
                RunWarning(
                    f"{run}:dead_agent:{node}:{attempt}",
                    "dead_agent",
                    "warn",
                    f"The agent of {node} is gone",
                    f"Attempt {attempt} of {node} started process {pid}, which is no longer running, and nothing was written for "
                    f"{_dur(now - newest)} (a live agent writes within {_dur(limits.dead_quiet_s)}). The run never recorded an end for it.",
                    run,
                    node,
                    newest,
                    round(now - newest),
                    round(limits.dead_quiet_s),
                    "seconds",
                )
            )
    return out
