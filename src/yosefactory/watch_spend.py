from __future__ import annotations

from dataclasses import dataclass
from operator import itemgetter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
from yosefactory.watch_base import Baseline, Limits, Row, RunWarning, _at, _attempt, _dur, _node, _num, _seconds, _usd


@dataclass(frozen=True, slots=True)
class _Observation:
    run: str
    now: float
    limits: Limits
    live: bool


@dataclass(frozen=True, slots=True)
class CostExcess:
    spent: float
    usual: float
    at_least: bool


def cost_excess(events: Sequence[Row], usual: Baseline | None, limits: Limits) -> CostExcess | None:
    ends = [e for e in events if e.get("type") == "end"]
    costs = [c for e in ends if (c := _num(e.get("cost_usd"))) is not None]
    if not costs or usual is None or usual.n < limits.history_min or not usual.cost_usd:
        return None
    spent = sum(costs)
    if spent < limits.usual_cost * usual.cost_usd:
        return None
    return CostExcess(spent, usual.cost_usd, len(costs) < len(ends))


def spend(
    current: _Observation, ev: Sequence[Row], segs: Sequence[Sequence[Row]], budget: float | None, usual: Baseline | None
) -> list[RunWarning]:
    run, _until, limits = current.run, current.now, current.limits
    ends = [e for e in ev if e.get("type") == "end"]
    costs = [(e, c) for e in ends if (c := _num(e.get("cost_usd"))) is not None]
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
    if usual is not None:
        out.extend(_usual_spend(current, ev, segs, usual, stamp))
    return out


def _usual_spend(
    current: _Observation,
    ev: Sequence[Row],
    segs: Sequence[Sequence[Row]],
    usual: Baseline,
    stamp: float,
) -> list[RunWarning]:
    run, until, limits = current.run, current.now, current.limits
    out: list[RunWarning] = []
    if usual.n >= limits.history_min:
        if (excess := cost_excess(ev, usual, limits)) is not None:
            floor = "at least " if excess.at_least else ""
            out.append(
                RunWarning(
                    f"{run}:cost_vs_usual",
                    "cost_vs_usual",
                    "warn",
                    "Costs more than usual",
                    f"{floor}{_usd(excess.spent)} so far; the usual for this workflow is {_usd(excess.usual)} (median of finished runs), "
                    f"and the warning starts at {limits.usual_cost:g} times that.",
                    run,
                    "",
                    stamp,
                    round(excess.spent, 4),
                    round(excess.usual, 4),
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
