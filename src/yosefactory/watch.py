from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory import usage as usage_ledger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

__all__ = [
    "Baseline",
    "CostExcess",
    "Limits",
    "NodeLimit",
    "PreflightOptions",
    "RunWarning",
    "ScanOptions",
    "baseline",
    "cost_excess",
    "node_limits",
    "preflight",
    "scan",
    "scan_repo",
]

from yosefactory.watch_base import (
    Baseline,
    Limits,
    NodeLimit,
    PlanView,
    RoutesView,
    Row,
    RunWarning,
    _at,
    _dur,
    _is,
    _num,
    _seconds,
    _segments,
    _usd,
)
from yosefactory.watch_live import ScanOptions, scan
from yosefactory.watch_spend import CostExcess, cost_excess


def node_limits(plan: PlanView) -> dict[str, NodeLimit]:
    return {s.node.id: NodeLimit(float(s.node.timeout_s), s.max_tries) for s in plan.steps}


_MAX_SIMULATED_STEPS = 10_000
_DEFAULT_LIMITS = Limits()


def worst_case(plan: PlanView) -> tuple[int, float]:
    steps = list(plan.steps)
    index = {s.node.id: i for i, s in enumerate(steps)}
    failures: dict[str, int] = {}
    launches, seconds, i, guard = 0, 0.0, 0, 0
    while i < len(steps) and guard < _MAX_SIMULATED_STEPS:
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


@dataclass(frozen=True, slots=True)
class PreflightOptions:
    routes: RoutesView | None = None
    usage_rows: Iterable[Mapping[str, object]] = ()
    now: float | None = None
    which: Callable[[str], str | None] = shutil.which
    usual: Baseline | None = None
    budget_usd: float | None = None
    limits: Limits = _DEFAULT_LIMITS


_DEFAULT_PREFLIGHT = PreflightOptions()


def preflight(
    plan: PlanView,
    options: PreflightOptions = _DEFAULT_PREFLIGHT,
) -> list[RunWarning]:
    routes, usage_rows, now, which, usual, budget_usd, limits = (
        options.routes,
        options.usage_rows,
        options.now,
        options.which,
        options.usual,
        options.budget_usd,
        options.limits,
    )
    now = time.time() if now is None else now
    name = plan.name
    out: list[RunWarning] = []
    launches, seconds = worst_case(plan)
    if launches > limits.max_agent_launches:
        out.append(
            RunWarning(
                f"preflight:{name}:loop_bound",
                "loop_bound",
                "warn",
                "This workflow can loop for a long time",
                f"If every gate fails until its last try, `{name}` launches the agent {launches} times "
                f"(node time limits add up to {_dur(seconds)}). "
                f"The warning starts above {limits.max_agent_launches} launches.",
                observed=launches,
                expected=limits.max_agent_launches,
                unit="launches",
            )
        )
    for step in plan.steps:
        node = step.node
        if node.kind in {"tool", "gate"} and node.argv and not node.argv[0].startswith("{") and which(node.argv[0]) is None:
            out.append(
                RunWarning(
                    f"preflight:{name}:missing:{node.argv[0]}",
                    "missing_tool",
                    "warn",
                    f"`{node.argv[0]}` is not installed",
                    f"Node {node.id} runs `{node.argv[0]}`, which is not on this machine's PATH; the run "
                    f"would fail at that node, after the earlier ones have spent time.",
                    node=node.id,
                    observed=node.argv[0],
                    expected="on PATH",
                )
            )
        if node.kind == "gate" and node.retry is not None and not node.retry.stop_if_same:
            out.append(
                RunWarning(
                    f"preflight:{name}:retry_blind:{node.id}",
                    "retry_blind",
                    "notice",
                    f"{node.id} retries even on an identical failure",
                    f"Gate {node.id} may retry up to {step.max_tries} times without stopping when the "
                    f"failure repeats unchanged; the other gates stop on a repeat.",
                    node=node.id,
                )
            )
    if routes is not None and any(s.node.kind == "agent" for s in plan.steps):
        out += _route_warnings(name, routes, usage_rows, now, which)
    if budget_usd is not None and usual is not None and usual.n >= limits.history_min and usual.cost_usd and budget_usd < usual.cost_usd:
        out.append(
            RunWarning(
                f"preflight:{name}:budget_low",
                "budget_low",
                "warn",
                "The budget is below what these runs cost",
                f"A {_usd(budget_usd)} budget; finished `{name}` runs usually cost "
                f"{_usd(usual.cost_usd)} (median of {usual.n}), so this one is likely to hit its cap.",
                observed=budget_usd,
                expected=round(usual.cost_usd, 4),
                unit="usd",
            )
        )
    return sorted(out, key=lambda w: (w.level != "warn", w.id))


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
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def baseline(
    runs: Mapping[str, Sequence[Row]],
    workflow: str,
    *,
    skip: str = "",
    limits: Limits = _DEFAULT_LIMITS,
    until: float | None = None,
) -> Baseline:
    costs: list[float] = []
    secs: list[float] = []
    outs: list[float] = []
    n = 0
    for run, rows in runs.items():
        ev = [e for e in rows if isinstance(e, dict) and (until is None or _at(e) <= until)]
        segs = _segments(ev)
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
        if c and len(c) == len(agent_ends):
            costs.append(sum(c))
        o = [x for e in ev if e.get("type") == "tokens" and (x := _num(e.get("output"))) is not None]
        if o:
            outs.append(sum(o))

    def med(xs: list[float]) -> float | None:
        return statistics.median(xs) if xs and len(xs) >= limits.history_min else None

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


def scan_repo(
    repo: Path, now: float | None = None, *, limits: Limits = _DEFAULT_LIMITS, alive: Callable[[int], bool] | None = _pid_alive
) -> Row:
    now = time.time() if now is None else now
    events_dir = repo / ".yose" / "events"
    runs = {p.stem: _read(p) for p in sorted(events_dir.glob("*.jsonl"))} if events_dir.is_dir() else {}
    plans: dict[str, dict[str, NodeLimit]] = {}
    found: list[RunWarning] = []
    for run, ev in runs.items():
        if ev and now - max(_at(e) for e in ev) > limits.recent_s:
            continue
        began = next((e for e in reversed(ev) if e.get("type") == "run" and e.get("state") == "start"), None)
        wf = str(began.get("workflow", "")) if began else ""
        if wf and wf not in plans:
            plans[wf] = _plan_limits(wf)
        usual = baseline(runs, wf, skip=run, limits=limits) if wf else None
        found += scan(run, ev, ScanOptions(now=now, nodes=plans.get(wf) or None, usual=usual, limits=limits, alive=alive))
    by_run: dict[str, list[Row]] = {}
    for w in found:
        by_run.setdefault(w.run, []).append(w.to_dict())
    return {"at": now, "warnings": [w.to_dict() for w in found], "by_run": by_run}


def _plan_limits(workflow: str) -> dict[str, NodeLimit]:
    try:
        import any_workflow

        return node_limits(any_workflow.compile_plan(any_workflow.load(Path(workflow).read_text(encoding="utf-8"))))
    except Exception:
        return {}


_CLI_DESCRIPTION = (
    "Early warnings for troubled runs: a few, plain, and each says what it was compared with. Warnings in"
    "form; nothing here stops a run.\n"
    "\n"
    "Two moments:\n"
    "\n"
    "- :func:`preflight` reads a compiled workflow (and, if given, the routes, the usage ledger and past "
    "runs) *before* a run starts:\n"
    "  a loop that can run too long, a program that is not installed, every license exhausted, a budget "
    "below what such runs usually cost.\n"
    "- :func:`scan` reads one run's event lines *while it runs* (or after): a command repeated, failures "
    "in a row, a retry on its last\n"
    "  attempt, spend near the budget or far above the usual, a node near its time limit, a context "
    "window filling up, a dead agent process.\n"
    "\n"
    'What it does not warn about: silence. The read model (``serve.model.Thresholds``) already says "quie'
    't" and "stuck" from the same files.\n'
    "A check that needs a past to compare with (the usual cost, duration, output tokens) stays silent unt"
    "il three finished runs of that\n"
    "workflow exist; unknown is never read as zero and never as a high number.\n"
    "\n"
    "The shape of one warning is :class:`Warning_` (``to_dict``): a stable ``id`` (the same trouble has t"
    "he same id on every scan, so a\n"
    "UI can show it once and let it be dismissed), ``code``, ``level`` (``notice`` | ``warn``), ``run``, "
    "``node``, ``at``, a one-line\n"
    "``title``, a ``detail`` in plain words that names the comparison, and ``observed`` / ``expected`` / "
    "``unit`` for a UI that wants to\n"
    "draw it. Standard library only, so the read model and the CLI can both call it.\n"
    "\n"
    "    python -m yosefactory.watch <repo> [--json] [--now EPOCH]\n"
    "    python -m yosefactory.watch --preflight <workflow.yaml> [<repo>] [--budget USD]\n"
)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m yosefactory.watch", description=_CLI_DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("repo", nargs="?", default=".")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--now", type=float)
    ap.add_argument("--preflight", metavar="WORKFLOW")
    ap.add_argument("--budget", type=float)
    args = ap.parse_args(argv)
    repo = Path(args.repo)
    if args.preflight:
        import any_workflow

        from yosefactory.routing import DEFAULT, load_routes

        plan = any_workflow.compile_plan(any_workflow.load(Path(args.preflight).read_text(encoding="utf-8")))
        routes_file = repo / ".yose" / "routes.toml"
        found = preflight(
            plan,
            PreflightOptions(
                routes=load_routes(routes_file) if routes_file.is_file() else DEFAULT,
                usage_rows=usage_ledger.read(repo / ".yose" / usage_ledger.LEDGER),
                now=args.now,
                usual=baseline({p.stem: _read(p) for p in (repo / ".yose" / "events").glob("*.jsonl")}, args.preflight),
                budget_usd=args.budget,
            ),
        )
        result: Row = {"warnings": [w.to_dict() for w in found]}
    else:
        result = scan_repo(repo, args.now)
    if args.json:
        json.dump(result, sys.stdout, indent=1)
        sys.stdout.write("\n")
    else:
        shown: list[Row] = result["warnings"] if isinstance(result["warnings"], list) else []
        for w in shown:
            sys.stdout.write(f"[{w['level']}] {w['run'] or 'preflight'} {w['title']}\n    {w['detail']}\n")
        if not shown:
            sys.stdout.write("no warnings\n")
    return 0


def _route_warnings(
    name: str, routes: RoutesView, usage_rows: Iterable[Mapping[str, object]], now: float, which: Callable[[str], str | None]
) -> list[RunWarning]:
    out: list[RunWarning] = []
    lics = list(routes.licenses)
    absent = [lic.name for lic in lics if which(lic.exe or lic.harness) is None]
    if absent and len(absent) == len(lics):
        out.append(
            RunWarning(
                f"preflight:{name}:no_agent",
                "missing_tool",
                "warn",
                "No agent program is installed",
                f"None of the licenses ({', '.join(absent)}) has its program on PATH, so no agent node can start.",
                observed="none",
                expected="one license",
                unit="",
            )
        )
    elif absent:
        out.append(
            RunWarning(
                f"preflight:{name}:agent_missing:{','.join(absent)}",
                "missing_tool",
                "notice",
                f"{', '.join(absent)}: program not installed",
                f"Licenses {', '.join(absent)} are listed in the routes but their program is not on PATH; runs fall to the others.",
                observed=len(absent),
                expected=0,
            )
        )
    closed = usage_ledger.blocked(list(usage_rows), now, routes.retry_unknown_s)
    shut = {lic.name: max((u for k, u in closed.items() if k == lic.name or k.startswith(lic.name + "/")), default=0.0) for lic in lics}
    shut = {k: v for k, v in shut.items() if v > now}
    if shut and len(shut) == len(lics):
        soon = min(shut.values())
        out.append(
            RunWarning(
                f"preflight:{name}:quota",
                "quota",
                "warn",
                "Every license is out of quota",
                f"All {len(lics)} licenses report an exhausted window; the first opens again in "
                f"{_dur(soon - now)}. An agent node would wait until then.",
                at=now,
                observed=len(shut),
                expected=0,
                unit="licenses",
            )
        )
    elif shut:
        out.append(
            RunWarning(
                f"preflight:{name}:quota:{','.join(sorted(shut))}",
                "quota",
                "notice",
                f"{', '.join(sorted(shut))}: out of quota",
                f"License {', '.join(sorted(shut))} is exhausted for now (until "
                f"{_dur(max(shut.values()) - now)} from now); runs use the other licenses and lose that one's warm cache.",
                at=now,
                observed=len(shut),
                expected=0,
                unit="licenses",
            )
        )
    return out


if __name__ == "__main__":
    raise SystemExit(main())
