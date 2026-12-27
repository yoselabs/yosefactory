# ruff: noqa: E501, C901, SIM102, B008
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
import os
import shutil
import statistics
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory import usage as usage_ledger

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

__all__ = ["Baseline", "Limits", "NodeLimit", "Warning_", "baseline", "node_limits", "preflight", "scan", "scan_repo"]

from yosefactory.watch_base import (
    Baseline,
    Limits,
    NodeLimit,
    Row,
    Warning_,
    _at,
    _dur,
    _is,
    _num,
    _Plan,
    _Routes,
    _seconds,
    _segments,
    _usd,
)
from yosefactory.watch_live import scan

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
