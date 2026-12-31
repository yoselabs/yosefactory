from __future__ import annotations

import datetime as dt
import os
import tempfile
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from any_agent import Outcome as Classified
from any_agent import RunHooks
from any_sandbox import UnenforceableError

from yosefactory import box, proc, usage, writers
from yosefactory.adapters import AgentReport, Launch, adapter
from yosefactory.flow import read_prompt
from yosefactory.place import claude_settings, env_for
from yosefactory.routing import DEFAULT, Choice, License, Pick, Routes, Wait, check_tiers, pick, spare, tier_of
from yosefactory.runner import Context, Executor, Outcome

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from any_agent.procs import Worker
    from any_workflow import Node


__all__ = ["agent", "compose", "own_key", "routed"]

_QUOTA_DAYS = 2
_TAIL = 4000
_HEAD = 300


ADVISORY = "advisory"


@dataclass(frozen=True, slots=True, kw_only=True)
class Timing:
    at: float
    seconds: float


def compose(node: Node, ctx: Context, *, resumed: bool = False) -> str:

    if ctx.prompts is not None:
        if node.id not in ctx.prompts:
            message = f"no fixed prompt for node {node.id!r}"
            raise ValueError(message)
        prompt = ctx.prompts[node.id]
    elif ctx.home is not None:
        prompt = read_prompt(node, ctx.home, home=True)
    else:
        message = "no fixed prompts or workflow home; refusing to read slot prompts"
        raise ValueError(message)
    if resumed:
        return _continuation(ctx)
    parts = [prompt.strip(), f"## Task\n{ctx.task}"]
    for name, text in ctx.outputs.items():
        if name in node.depends_on and text.strip():
            cut = f"[... {len(text) - _TAIL} characters cut ...]\n" if len(text) > _TAIL else ""
            parts.append(f"## Output of {name}\n{cut}{text[-_TAIL:]}")
    if ctx.attempt > 1:
        parts.append(f"## The previous attempt failed (attempt {ctx.attempt - 1}); fix this\n{ctx.feedback or 'No output was reported.'}")
    elif ctx.feedback:
        parts.append(f"## Failure context\n{ctx.feedback}")
    return "\n\n".join(parts)


def _continuation(ctx: Context) -> str:

    if ctx.attempt > 1 and ctx.feedback:
        return f"## The previous attempt failed (attempt {ctx.attempt - 1}); fix this\n{ctx.feedback}"
    return "Continue where you stopped. Nothing else has changed; finish the task."


def session_id(run: str, node: str, attempt: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"yosefactory/{run}/{node}/{attempt}"))


def routed(
    routes: Routes = DEFAULT,
    ledger: Path | None = None,
    clock: Callable[[], float] = time.time,
    *,
    launch: Callable[[Node, Context, Pick, str, dict[str, str]], AgentReport] | None = None,
) -> Executor:

    memory: list[usage.Row] = []

    def execute(node: Node, ctx: Context) -> Outcome:
        env = env_for("agent", os.environ)
        try:
            prompt = compose(node, ctx)
            tier, pinned = tier_of(node, routes, ctx.attempt)
        except (OSError, ValueError) as exc:
            return Outcome(ok=False, output=f"no launch: {exc}")
        state = _State(Setup(routes, ledger, memory, clock, launch), prompt, tier, pinned, env)
        for _ in range(1 + sum(len(choices) for lic in routes.licenses for choices in lic.models.values())):
            done = _attempt(node, ctx, usage.read(ledger) if ledger is not None else memory, state)
            if done is not None:
                return done
        return Outcome(ok=False, output="waiting for quota: every license refused", wait_until=clock() + routes.retry_unknown_s)

    return _advisory(execute, routes)


@dataclass(frozen=True, slots=True)
class Setup:
    routes: Routes
    ledger: Path | None
    memory: list[usage.Row]
    clock: Callable[[], float]
    launch: Callable[[Node, Context, Pick, str, dict[str, str]], AgentReport] | None


@dataclass(slots=True)
class _State:
    setup: Setup
    prompt: str
    tier: str
    pinned: Choice | None
    env: dict[str, str]
    crashed: bool = False
    fresh: bool = False


def _attempt(node: Node, ctx: Context, rows: Sequence[usage.Row], state: _State) -> Outcome | None:

    setup = state.setup
    now = setup.clock()
    spend = usage.spent(rows, ctx.run)
    if ctx.budget_usd is not None and spend.usd >= ctx.budget_usd:
        return Outcome(ok=False, final=True, output=_over_budget(ctx.budget_usd, spend))
    run_ctx = ctx if ctx.budget_usd is None else replace(ctx, budget_usd=ctx.budget_usd - spend.usd)
    try:
        choice = _choose(setup.routes, state.pinned, state.tier, (rows, now), state.env)
        if isinstance(choice, Wait):
            return Outcome(ok=False, output=f"waiting for quota: {choice.why}", wait_until=choice.until, waits_on=choice.plans)
        before = None if state.fresh else _resumable(rows, node, ctx, choice)
        report = _start(setup.launch, (node, run_ctx, choice, state.prompt, state.env), before)
    except (ValueError, UnenforceableError) as refusal:
        return Outcome(ok=False, output=f"no launch: {refusal}")
    if report is None:
        state.fresh = True
        return None
    row = _row(node, ctx, choice, report, Timing(at=now, seconds=setup.clock() - now))
    _record(setup.memory, setup.ledger, row)
    return _after(node, ctx, (report, row), state)


def _after(node: Node, ctx: Context, launched: tuple[AgentReport, usage.Row], state: _State) -> Outcome | None:

    report, row = launched
    stamp = row["at"]
    at = float(stamp) if isinstance(stamp, (int, float)) else time.time()
    early = _early(report, row, ctx, at, state.setup.routes.retry_unknown_s)
    if early is not None:
        return _measured(early, report)
    if report.verdict == "failed" and not state.crashed:
        state.crashed = True
        return None
    if state.pinned is not None and row["exhaustion"] != "none":
        closed = usage.blocked([row], state.setup.clock(), state.setup.routes.retry_unknown_s)
        if closed:
            return Outcome(ok=False, output=f"waiting for quota: {report.reason or report.verdict}", wait_until=max(closed.values()))
    if row["exhaustion"] == "none" or state.pinned is not None or report.state == "done":
        return _measured(_final(node, ctx, report, row, state.env), report)
    return None


def _start(
    launch: Callable[[Node, Context, Pick, str, dict[str, str]], AgentReport] | None,
    args: tuple[Node, Context, Pick, str, dict[str, str]],
    before: Mapping[str, object] | None,
) -> AgentReport | None:
    node, ctx, choice, prompt, env = args
    fire = launch or launch_agent
    if before is None:
        return fire(node, ctx, choice, prompt, env)
    report = fire(node, ctx, replace(choice, resume=str(before["session"])), compose(node, ctx, resumed=True), env)
    return None if _no_such_session(report) else report


def _over_budget(budget: float, spend: usage.Spend) -> str:

    text = f"budget: this run has already spent ${spend.usd:.4f} of its ${budget:.4f} ceiling across {spend.launches} launch(es)."
    if spend.unknown:
        text += f" {spend.unknown} launch(es) reported no cost and are not counted, so the real spend may be higher."
    return text


def _resumable(rows: Sequence[usage.Row], node: Node, ctx: Context, choice: Pick) -> Mapping[str, object] | None:
    if choice.license.harness != "claude":
        return None
    last = usage.last_session(rows, ctx.run, node.id)
    if last is None or last.get("harness") != "claude" or last.get("license") != choice.license.name:
        return None
    return last


def _no_such_session(report: AgentReport) -> bool:

    return report.verdict == "failed" and "no conversation found" in f"{report.detail} {report.text}".lower()


def _measured(outcome: Outcome, report: AgentReport) -> Outcome:

    return replace(outcome, usage=report.usage, cost_usd=report.cost_usd, turns=report.turns, session=report.ref)


def _record(memory: list[usage.Row], ledger: Path | None, row: usage.Row) -> None:
    memory.append(row)
    if ledger is not None:
        usage.append(ledger, row)


def _early(report: AgentReport, row: usage.Row, ctx: Context, now: float, retry_s: int) -> Outcome | None:

    if report.verdict == "limit" and row["exhaustion"] == "none":
        until = report.resets_at if report.resets_at and report.resets_at > now else now + retry_s
        return Outcome(ok=False, output=f"waiting for quota: {report.reason}", wait_until=until)
    if writers.halted(ctx.slot):
        return _outcome(report)
    return None


def _final(node: Node, ctx: Context, report: AgentReport, row: usage.Row, env: dict[str, str]) -> Outcome:

    if report.verdict == "timeout" and _left_work(ctx.slot, env):
        return Outcome(ok=True, output=_handed_over(node, report, row))
    done = _outcome(report)
    if done.ok:
        return done
    note = f"\n(used before it ended: {_spent(row)})"
    text = done.output if len(done.output) + len(note) <= _TAIL else done.output[:_HEAD] + done.output[-(_TAIL - _HEAD - len(note)) :]
    return Outcome(ok=False, output=text + note)


def _left_work(slot: Path, env: dict[str, str]) -> bool:

    code, output = proc.run(("git", "status", "--porcelain"), slot, env=env, timeout=60)
    return code == 0 and bool(output.strip())


def _handed_over(node: Node, report: AgentReport, row: usage.Row) -> str:

    return (
        f"timeout: stopped at this step's limit of {node.timeout_s}s; what it left in the slot goes to the next check.\n"
        f"Used before the stop: {_spent(row)}.\n{(report.text or report.detail)[-(_TAIL - 400) :]}"
        + (f"\n{report.notice}" if report.notice else "")
    )


def _spent(row: usage.Row) -> str:

    if row["input"] is None and row["output"] is None:
        tokens = "tokens unknown"
    else:
        part = " (partial: the run was stopped)" if row["incomplete"] or row["state"] != "done" else ""
        tokens = f"{row['input'] or 0} input and {row['output'] or 0} output tokens{part}"
    return f"{tokens}, cost {'unknown' if row['cost_usd'] is None else '$' + format(row['cost_usd'], '.4f')}"


class _Routed:
    def __init__(self, run: Executor, routes: Routes) -> None:
        self._run, self._routes = run, routes

    def __call__(self, node: Node, ctx: Context) -> Outcome:
        outcome = self._run(node, ctx)
        if node.role == ADVISORY and not outcome.ok and outcome.wait_until is None:
            return replace(outcome, ok=True, output=f"advisory step failed, no findings: {outcome.output}")
        return outcome

    def preflight(self, nodes: Sequence[Node]) -> None:
        wrong = check_tiers([n for n in nodes if n.kind == "agent" and n.exec == "prompt"], self._routes)
        if wrong:
            message = "refused before any paid step: " + "; ".join(wrong)
            raise ValueError(message)


def _advisory(run: Executor, routes: Routes) -> Executor:
    return _Routed(run, routes)


def agent(node: Node, ctx: Context) -> Outcome:

    return routed()(node, ctx)


def _spare(routes: Routes, env: dict[str, str], now: float) -> set[str]:

    out: set[str] = set()
    for lic in routes.licenses:
        try:
            home = box.own_home(lic.harness, env)
            readings = adapter(lic.harness).harness(home, Path(tempfile.gettempdir())).quota(home, _QUOTA_DAYS)
        except ValueError:
            continue
        if readings and any(spare(w.used_percent, w.window_minutes, w.resets_at, now) for w in readings[-1].windows):
            out.add(lic.name)
    return out


def launch_agent(node: Node, ctx: Context, choice: Pick, prompt: str, env: dict[str, str]) -> AgentReport:

    lic = choice.license
    chosen = adapter(lic.harness)
    read_only = node.role in {"reviewer", ADVISORY}
    codex_sandbox = lic.sandbox
    if lic.harness == "codex":
        place = "direct" if lic.sandbox == "danger-full-access" and ctx.place.where != "sandbox" else "sandbox"
        if place == "sandbox" and lic.sandbox == "danger-full-access":
            codex_sandbox = "workspace-write"
    else:
        place = "sandbox" if ctx.place.where == "sandbox" or (ctx.place.protect and lic.harness == "claude") else "direct"
    live = ctx.events.sink(node.id, ctx.attempt, choice.choice.model, lic.harness) if ctx.events else None
    started: list[int] = []

    def note(worker: Worker) -> None:
        started.append(worker.pgid)
        writers.note(ctx.slot, worker.pgid)

    launch = Launch(
        cwd=ctx.slot,
        prompt=prompt,
        timeout_s=float(node.timeout_s),
        model=choice.choice.model,
        effort=choice.choice.effort,
        budget_usd=ctx.budget_usd,
        place=place,
        settings=claude_settings(ctx.place),
        live=live,
        hooks=RunHooks(started=note),
        credits=lic.credits,
        resume=choice.resume,
        session=session_id(ctx.run, node.id, ctx.attempt) if lic.harness == "claude" and choice.resume is None else "",
        auth=lic.auth,
        api_key_env=lic.api_key_env,
        codex_sandbox="" if place == "direct" else codex_sandbox,
        read_only=read_only,
        box=box.policy(ctx.slot, ctx.place, lic.harness, lic.exe or chosen.exe, os.environ),
    )
    try:
        return chosen.start(launch, os.environ, exe=lic.exe, base=env, key=own_key(lic))
    finally:
        for pgid in started:
            if not _group_alive(pgid):
                writers.forget(ctx.slot, pgid)


def own_key(lic: License) -> dict[str, str]:
    if lic.auth != "api_key":
        return {}
    key = os.environ.get(lic.api_key_env, "")
    if not key:
        message = f"license {lic.name!r} signs in with an API key but {lic.api_key_env} is not set in the factory's environment"
        raise ValueError(message)
    return {lic.api_key_env: key}


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _row(node: Node, ctx: Context, choice: Pick, report: AgentReport, options: Timing) -> usage.Row:
    at = options.at
    seconds = options.seconds
    result = report.raw
    cls = result.outcome.classification if result else None
    limits = result.summary.rate_limits if result else ()
    refused = report.on_credits and not choice.license.credits
    limit = next((r for r in limits if r.exhausted), None)
    if limit is None and refused and limits:
        limit = limits[-1]
    exhaustion = "usage_credits" if refused else cls.exhaustion if isinstance(cls, Classified) else "none"
    return {
        "at": at,
        "run": ctx.run,
        "node": node.id,
        "attempt": ctx.attempt,
        "license": choice.license.name,
        "harness": choice.license.harness,
        "tier": choice.tier,
        "model": choice.choice.model,
        "answered_by": report.model,
        "effort": choice.choice.effort,
        "why": choice.why,
        "state": report.state,
        "verdict": report.verdict,
        "reason": report.reason,
        "exhaustion": exhaustion,
        "on_credits": report.on_credits,
        "limits": [
            {"window": r.window, "used": r.used, "resets_at": r.resets_at, "status": r.status} for r in limits if r.used is not None
        ],
        "window": limit.window if limit else None,
        "resets_at": limit.resets_at if limit else report.resets_at,
        "input": report.usage.input,
        "cached": report.usage.cached,
        "cache_write": report.usage.cache_write,
        "output": report.usage.output,
        "reasoning": report.usage.reasoning,
        "requests": report.usage.requests,
        "incomplete": report.usage.incomplete,
        "usage_known": _known(report),
        "cost_usd": report.cost_usd,
        "context_tokens": report.context.tokens,
        "context_peak": report.context.peak_tokens,
        "context_window": report.context.window_tokens,
        "compactions": report.context.compactions,
        "denials": list(report.denials),
        "session": report.ref,
        "seconds": round(seconds, 3),
        "cli": report.harness_version,
    }


def _known(report: AgentReport) -> str:

    if report.usage.input is None and report.usage.output is None:
        return "unknown"
    return "partial" if report.usage.incomplete or report.state != "done" else "complete"


def _outcome(report: AgentReport) -> Outcome:

    notes = ""
    if report.denials:
        notes += "\nTool calls denied:\n" + "\n".join(report.denials)
    if report.notice:
        notes += f"\n{report.notice}"
    result = report.raw
    if report.ok and result is not None and result.summary.res.get("usage_incomplete"):
        return Outcome(ok=False, output="no result: the agent run ended without its result event" + notes)
    if report.ok:
        return Outcome(ok=True, output=(report.text or report.detail)[-_TAIL:] + notes)
    text = report.detail or report.text or report.reason
    until = ""
    if report.verdict == "limit" and report.resets_at:
        until = " until " + dt.datetime.fromtimestamp(report.resets_at, dt.UTC).strftime("%Y-%m-%dT%H:%MZ")
    reason = f" {report.reason}" if report.reason and report.reason != report.verdict else ""
    head = f"{report.verdict}:{reason}{until} "
    return Outcome(ok=False, output=head + text[-(_TAIL - len(head)) :] + notes)


def _choose(
    routes: Routes, pinned: Choice | None, tier: str, history: tuple[Sequence[usage.Row], float], env: dict[str, str]
) -> Pick | Wait:
    rows, now = history
    if pinned is not None:
        lic = next((x for x in routes.licenses if any(c.model == pinned.model for cs in x.models.values() for c in cs)), routes.licenses[0])
        closed = usage.blocked(rows, now, routes.retry_unknown_s)
        until = max(closed.get(lic.name, 0.0), closed.get(f"{lic.name}/{pinned.model}", 0.0))
        if until > now:
            return Wait(until, f"{lic.name} is exhausted and the node pins {pinned.model}", (lic.name,))
        return Pick(lic, pinned, "", "the node pins its model")
    return pick(routes, tier, usage.blocked(rows, now, routes.retry_unknown_s), now, _spare(routes, env, now))
