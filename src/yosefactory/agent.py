"""The ``prompt`` executor (the one for a node of kind agent): one headless agent CLI run in the slot, through shelf's any-agent.

The node's ``prompt`` is a file in the workflow's folder (in the slot when the run has none). The task and the last failure are
appended to it, and the run may edit the slot. The run is ok when any-agent says it finished (``done``) and its result event was
seen; its answer text is the node's output.

Routing picks the license, model and effort (:mod:`yosefactory.routing`). Every launch is a row in the usage ledger. A launch the
vendor refused for an exhausted window moves the node to the next license; with none open the node asks the runner to wait.
A license bills usage credits only when its ``credits`` is on: otherwise the launch is stopped at the first report of one.
"""

from __future__ import annotations

import datetime as dt
import os
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from any_agent import Outcome as Classified
from any_agent import RunHooks
from any_sandbox import UnenforceableError

from yosefactory import box, proc, usage, writers
from yosefactory.adapters import AgentReport, Launch, adapter
from yosefactory.place import claude_settings, env_for
from yosefactory.routing import DEFAULT, Pick, Routes, Wait, pick, spare, tier_of
from yosefactory.runner import Context, Executor, Outcome

if TYPE_CHECKING:
    from collections.abc import Callable

    from any_agent.procs import Worker
    from any_workflow import Node


__all__ = ["agent", "compose", "routed"]

_QUOTA_DAYS = 2
_TAIL = 4000
_HEAD = 300


ADVISORY = "advisory"  # a node with ``role: advisory`` may fail without failing the run


def compose(node: Node, ctx: Context) -> str:
    """The prompt: the node's prompt file, the task, what the nodes it depends on said and what the last attempt failed on.

    Only ``depends_on`` outputs go in: a prompt that repeated every earlier output would grow with the workflow.
    """
    folder = (ctx.home or ctx.slot).resolve()
    path = (folder / node.prompt).resolve()
    if not path.is_relative_to(folder):
        message = f"prompt {node.prompt!r} is outside {'the workflow folder' if ctx.home else 'the slot'}"
        raise ValueError(message)
    parts = [path.read_text(encoding="utf-8").strip(), f"## Task\n{ctx.task}"]
    for name, text in ctx.outputs.items():
        if name in node.depends_on and text.strip():
            cut = f"[... {len(text) - _TAIL} characters cut ...]\n" if len(text) > _TAIL else ""
            parts.append(f"## Output of {name}\n{cut}{text[-_TAIL:]}")
    if ctx.attempt > 1:
        parts.append(f"## The previous attempt failed (attempt {ctx.attempt - 1}); fix this\n{ctx.feedback or 'No output was reported.'}")
    elif ctx.feedback:
        parts.append(f"## Failure context\n{ctx.feedback}")
    return "\n\n".join(parts)


def routed(routes: Routes = DEFAULT, ledger: Path | None = None, clock: Callable[[], float] = time.time) -> Executor:
    """The executor for ``routes``. ``ledger`` is the usage file; without one, exhaustion is remembered for this process only."""
    memory: list[usage.Row] = []

    def execute(node: Node, ctx: Context) -> Outcome:
        env = env_for("agent", os.environ)
        try:
            prompt = compose(node, ctx)
            tier, pinned = tier_of(node, routes, ctx.attempt)
        except (OSError, ValueError) as exc:  # an unreadable prompt or invalid tier fails before anything is launched
            return Outcome(ok=False, output=f"no launch: {exc}")
        crashed = False
        for _ in range(1 + sum(len(choices) for lic in routes.licenses for choices in lic.models.values())):
            now = clock()
            rows = usage.read(ledger) if ledger is not None else memory
            try:
                if pinned is not None:
                    choice = Pick(routes.licenses[0], pinned, "", "the node pins its model")
                else:
                    choice = pick(routes, tier, usage.blocked(rows, now, routes.retry_unknown_s), now, _spare(routes, env, now))
                if isinstance(choice, Wait):
                    return Outcome(ok=False, output=f"waiting for quota: {choice.why}", wait_until=choice.until)
                report = _launch(node, ctx, choice, prompt, env)
            except (ValueError, UnenforceableError) as refusal:
                return Outcome(ok=False, output=f"no launch: {refusal}")
            row = _row(node, ctx, choice, report, at=now, seconds=clock() - now)
            _record(memory, ledger, row)
            early = _early(report, row, ctx, now, routes.retry_unknown_s)
            if early is not None:
                return _measured(early, report)
            if report.verdict == "failed" and not crashed:
                crashed = True  # the CLI died or the API failed: one more launch of the same agent before the node fails
                continue
            if row["exhaustion"] == "none" or pinned is not None or report.state == "done":
                # Work that finished is kept, even when its last request closed the license.
                return _measured(_final(node, ctx, report, row, env), report)
        return Outcome(ok=False, output="waiting for quota: every license refused", wait_until=clock() + routes.retry_unknown_s)

    return _advisory(execute)


def _measured(outcome: Outcome, report: AgentReport) -> Outcome:
    """Keep the terminal launch's measurements independent of how its verdict is presented."""
    return replace(outcome, usage=report.usage, cost_usd=report.cost_usd, turns=report.turns, session=report.ref)


def _record(memory: list[usage.Row], ledger: Path | None, row: usage.Row) -> None:
    memory.append(row)
    if ledger is not None:
        usage.append(ledger, row)


def _early(report: AgentReport, row: usage.Row, ctx: Context, now: float, retry_s: int) -> Outcome | None:
    """What ends the node before retry and the next license are considered: a throttle to wait out, or a run told to stop."""
    if report.verdict == "limit" and row["exhaustion"] == "none":
        # Throttled with no window event (a 429, "usage limit reached"): a quota wait, not a failure that spends a try.
        until = report.resets_at if report.resets_at and report.resets_at > now else now + retry_s
        return Outcome(ok=False, output=f"waiting for quota: {report.reason}", wait_until=until)
    if writers.halted(ctx.slot):
        return _outcome(report)  # the run was told to stop: what died was killed by us, and nothing is launched again
    return None


def _final(node: Node, ctx: Context, report: AgentReport, row: usage.Row, env: dict[str, str]) -> Outcome:
    """The node's outcome once no other license will be tried. A failure says what the launch used before it ended."""
    if report.verdict == "timeout" and _left_work(ctx.slot, env):
        return Outcome(ok=True, output=_handed_over(node, report, row))
    done = _outcome(report)
    if done.ok:
        return done
    note = f"\n(used before it ended: {_spent(row)})"
    text = done.output if len(done.output) + len(note) <= _TAIL else done.output[:_HEAD] + done.output[-(_TAIL - _HEAD - len(note)) :]
    return Outcome(ok=False, output=text + note)  # the verdict still leads


def _left_work(slot: Path, env: dict[str, str]) -> bool:
    """True when git sees a change in the slot: something a check can judge."""
    code, output = proc.run(("git", "status", "--porcelain"), slot, env=env, timeout=60)
    return code == 0 and bool(output.strip())


def _handed_over(node: Node, report: AgentReport, row: usage.Row) -> str:
    """The output of an agent step stopped at its time limit with work in the slot. The step counts as finished so that the check
    after it judges that work: a change that is complete goes on, one that is not comes back with the check's reason. Nothing is
    published on this step's word, since an agent step's word never decided anything."""
    return (
        f"timeout: stopped at this step's limit of {node.timeout_s}s; what it left in the slot goes to the next check.\n"
        f"Used before the stop: {_spent(row)}.\n{(report.text or report.detail)[-(_TAIL - 400) :]}"
        + (f"\n{report.notice}" if report.notice else "")
    )


def _spent(row: usage.Row) -> str:
    """Tokens and cost of one launch in words; what the CLI did not report is said to be unknown, never left out."""
    if row["input"] is None and row["output"] is None:
        tokens = "tokens unknown"
    else:
        part = " (partial: the run was stopped)" if row["incomplete"] or row["state"] != "done" else ""
        tokens = f"{row['input'] or 0} input and {row['output'] or 0} output tokens{part}"
    return f"{tokens}, cost {'unknown' if row['cost_usd'] is None else '$' + format(row['cost_usd'], '.4f')}"


def _advisory(run: Executor) -> Executor:
    """An advisory agent (the reviewer) never stops the run: its failure is recorded as its output and the next check decides
    what to print. Waiting for quota still waits: nothing was tried yet."""

    def execute(node: Node, ctx: Context) -> Outcome:
        outcome = run(node, ctx)
        if node.role == ADVISORY and not outcome.ok and outcome.wait_until is None:
            return replace(outcome, ok=True, output=f"advisory step failed, no findings: {outcome.output}")
        return outcome

    return execute


def agent(node: Node, ctx: Context) -> Outcome:
    """The default routes with no ledger. Each call starts clean: a module-wide executor would carry one run's exhaustion into the next."""
    return routed()(node, ctx)


def _spare(routes: Routes, env: dict[str, str], now: float) -> set[str]:
    """Licenses whose newest quota report shows a weekly window about to expire unused (today only Codex reports one)."""
    out: set[str] = set()
    for lic in routes.licenses:
        try:
            home = box.own_home(lic.harness, env)  # the quota reports of factory launches are written there
            readings = adapter(lic.harness).harness(home, Path(tempfile.gettempdir())).quota(home, _QUOTA_DAYS)
        except ValueError:  # a license for an agent the factory does not know: the launch says so, the quota check stays quiet
            continue
        if readings and any(spare(w.used_percent, w.window_minutes, w.resets_at, now) for w in readings[-1].windows):
            out.add(lic.name)
    return out


def _launch(node: Node, ctx: Context, choice: Pick, prompt: str, env: dict[str, str]) -> AgentReport:
    """One boxed CLI launch through the license's adapter, with its own permission mode nested inside."""
    lic = choice.license
    chosen = adapter(lic.harness)
    codex_sandbox = lic.sandbox
    if lic.harness == "codex":
        place = "direct" if lic.sandbox == "danger-full-access" and ctx.place.where != "sandbox" else "sandbox"
        if place == "sandbox" and lic.sandbox == "danger-full-access":
            codex_sandbox = "workspace-write"
    else:
        place = "sandbox" if ctx.place.where == "sandbox" or (ctx.place.protect and lic.harness == "claude") else "direct"
    live = ctx.events.sink(node.id, ctx.attempt, choice.choice.model) if ctx.events else None
    started: list[int] = []

    def note(worker: Worker) -> None:
        started.append(worker.pgid)
        writers.note(ctx.slot, worker.pgid)  # the slot is in use for as long as this group lives, whatever happens to the runner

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
        codex_sandbox="" if place == "direct" else codex_sandbox,
        box=box.policy(ctx.slot, ctx.place, lic.harness, lic.exe or chosen.exe, os.environ),
    )
    try:
        return chosen.start(launch, os.environ, exe=lic.exe, base=env)
    finally:
        for pgid in started:
            if not _group_alive(pgid):
                writers.forget(ctx.slot, pgid)


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _row(node: Node, ctx: Context, choice: Pick, report: AgentReport, *, at: float, seconds: float) -> usage.Row:
    """The ledger row: what routing needs (license, exhaustion, reset) and what the owner compares agents by (verdict, counts,
    cost, context, the session to resume). A count or a cost the CLI did not report is ``null``, never 0."""
    result = report.raw
    cls = result.outcome.classification if result else None
    limits = result.summary.rate_limits if result else ()
    refused = report.on_credits and not choice.license.credits
    limit = next((r for r in limits if r.exhausted), None)
    if limit is None and refused and limits:
        limit = limits[-1]  # the plan window that ran out: its reset is when the license opens again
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
    """How much of the launch's usage is on record: ``complete`` (the CLI's own final figures), ``partial`` (the steps seen
    before the run was stopped or died) or ``unknown`` (nothing was reported). A stopped launch is never silent about it."""
    if report.usage.input is None and report.usage.output is None:
        return "unknown"
    return "partial" if report.usage.incomplete or report.state != "done" else "complete"


def _outcome(report: AgentReport) -> Outcome:
    """A run that did not finish leads its output with the verdict (``refused``, ``denied``, ``limit``, ``credit``, ``budget``,
    ``login``, ``timeout``, ``stopped``, ``failed``), so a retry rule and a person can tell the cases apart by the first word."""
    notes = ""
    if report.denials:
        notes += "\nTool calls denied:\n" + "\n".join(report.denials)
    if report.notice:
        notes += f"\n{report.notice}"
    result = report.raw
    if report.ok and result is not None and result.summary.res.get("usage_incomplete"):
        # Exit 0 with no result event: the run ended before it answered, and what it printed is raw stream, not an answer.
        return Outcome(ok=False, output="no result: the agent run ended without its result event" + notes)
    if report.ok:
        return Outcome(ok=True, output=(report.text or report.detail)[-_TAIL:] + notes)
    text = report.detail or report.text or report.reason  # the error first: a dead CLI's "text" is the tail of its raw stream
    until = ""
    if report.verdict == "limit" and report.resets_at:
        until = " until " + dt.datetime.fromtimestamp(report.resets_at, dt.UTC).strftime("%Y-%m-%dT%H:%MZ")
    reason = f" {report.reason}" if report.reason and report.reason != report.verdict else ""
    head = f"{report.verdict}:{reason}{until} "
    return Outcome(ok=False, output=head + text[-(_TAIL - len(head)) :] + notes)  # the verdict leads; only the text is cut from its tail
