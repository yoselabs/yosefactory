"""The ``prompt`` executor (the one for a node of kind agent): one headless agent CLI run in the slot, through shelf's any-agent.

The node's ``prompt`` is a file in the workflow's folder (in the slot when the run has none). The task and the last failure are
appended to it, and the run may edit the slot. The run is ok when any-agent says it finished (``done``) and its result event was
seen; its answer text is the node's output.

Routing picks the license, model and effort (:mod:`yosefactory.routing`). Every launch is a row in the usage ledger. A launch the
vendor refused for an exhausted window moves the node to the next license; with none open the node asks the runner to wait.
A license bills usage credits only when its ``credits`` is on: otherwise the launch is stopped at the first report of one.
"""

from __future__ import annotations

import json
import os
import time
from typing import TYPE_CHECKING, override

from any_agent import AttemptResult, ClaudeHarness, CodexHarness, LaunchInputs, RunHooks, RunOutcome, finish_attempt, run
from any_agent import Outcome as Classified

from yosefactory import usage, writers
from yosefactory.place import claude_settings, env_for
from yosefactory.routing import DEFAULT, Pick, Routes, Wait, pick, spare, tier_of
from yosefactory.runner import Context, Executor, Outcome

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from any_agent import Harness
    from any_agent.events import HarnessEvent
    from any_agent.procs import Worker
    from any_workflow import Node


__all__ = ["agent", "compose", "routed"]

_QUOTA_DAYS = 2
_TAIL = 4000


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
    parts += [f"## Output of {name}\n{text[-_TAIL:]}" for name, text in ctx.outputs.items() if name in node.depends_on and text.strip()]
    if ctx.feedback:
        parts.append(f"## The previous attempt failed (attempt {ctx.attempt - 1}); fix this\n{ctx.feedback}")
    return "\n\n".join(parts)


def routed(routes: Routes = DEFAULT, ledger: Path | None = None, clock: Callable[[], float] = time.time) -> Executor:
    """The executor for ``routes``. ``ledger`` is the usage file; without one, exhaustion is remembered for this process only."""
    memory: list[usage.Row] = []

    def execute(node: Node, ctx: Context) -> Outcome:
        env = env_for("agent", os.environ)
        try:
            prompt = compose(node, ctx)
        except (OSError, ValueError) as exc:  # a prompt that cannot be read fails the node before anything is launched
            return Outcome(ok=False, output=f"no launch: {exc}")
        tier, pinned = tier_of(node, routes, ctx.attempt)
        for _ in range(sum(len(choices) for lic in routes.licenses for choices in lic.models.values())):
            now = clock()
            rows = usage.read(ledger) if ledger is not None else memory
            if pinned is not None:
                choice = Pick(routes.licenses[0], pinned, "", "the node pins its model")
            else:
                choice = pick(routes, tier, usage.blocked(rows, now, routes.retry_unknown_s), now, _spare(routes, env, now))
            if isinstance(choice, Wait):
                return Outcome(ok=False, output=f"waiting for quota: {choice.why}", wait_until=choice.until)
            result, on_credits = _launch(node, ctx, choice, prompt, env)
            row = _row(node, ctx, choice, result, at=now, seconds=clock() - now, on_credits=on_credits)
            memory.append(row)
            if ledger is not None:
                usage.append(ledger, row)
            if row["exhaustion"] == "none" or pinned is not None or result.outcome.state == "done":
                return _outcome(result)  # work that finished is kept, even when its last request was the one that closed the license
        return Outcome(ok=False, output="waiting for quota: every license refused", wait_until=clock() + routes.retry_unknown_s)

    return execute


def agent(node: Node, ctx: Context) -> Outcome:
    """The default routes with no ledger. Each call starts clean: a module-wide executor would carry one run's exhaustion into the next."""
    return routed()(node, ctx)


class _Claude(ClaudeHarness):
    """Claude Code says in its rate-limit report when a request was billed to usage credits; any-agent does not keep that yet."""

    on_credits = False

    @override
    def parse_line(self, line: str) -> list[HarnessEvent]:
        if '"rate_limit_event"' in line:
            try:
                info = json.loads(line).get("rate_limit_info")
            except ValueError:
                info = None
            if isinstance(info, dict) and (info.get("isUsingOverage") is True or info.get("overageInUse") is True):
                self.on_credits = True
        return super().parse_line(line)


def _harness(kind: str, env: dict[str, str]) -> Harness:
    if kind == "claude":
        return _Claude(env=env)
    if kind == "codex":
        return CodexHarness(env=env)
    message = f"no harness {kind!r}: claude or codex"
    raise ValueError(message)


def _spare(routes: Routes, env: dict[str, str], now: float) -> set[str]:
    """Licenses whose newest quota report shows a weekly window about to expire unused (today only Codex reports one)."""
    out: set[str] = set()
    for lic in routes.licenses:
        readings = _harness(lic.harness, env).quota(env, _QUOTA_DAYS)
        if readings and any(spare(w.used_percent, w.window_minutes, w.resets_at, now) for w in readings[-1].windows):
            out.add(lic.name)
    return out


def _launch(node: Node, ctx: Context, choice: Pick, prompt: str, env: dict[str, str]) -> tuple[AttemptResult, bool]:
    lic = choice.license
    harness = _harness(lic.harness, env)
    codex = lic.harness == "codex"
    inputs = LaunchInputs(
        exe=lic.exe or lic.harness,
        cwd=str(ctx.slot),
        model=choice.choice.model,
        effort=choice.choice.effort,
        prompt=prompt,
        env=env,
        write=True,
        settings="" if codex else claude_settings(ctx.place),
        sandbox=(lic.sandbox or "workspace-write") if codex else "",
        budget_usd=None if codex else ctx.budget_usd,
    )
    live = ctx.events.sink(node.id, ctx.attempt, choice.choice.model) if ctx.events else None
    started: list[int] = []

    def note(worker: Worker) -> None:
        started.append(worker.pgid)
        writers.note(ctx.slot, worker.pgid)  # the slot is in use for as long as this group lives, whatever happens to the runner

    def gone() -> tuple[str, str] | None:
        if not lic.credits and isinstance(harness, _Claude) and harness.on_credits:
            return "credit", "the plan began billing usage credits and this license does not allow them"
        return None

    def execute() -> RunOutcome:
        return run(harness, harness.launch_spec(inputs), float(node.timeout_s), RunHooks(started=note), live=live, gone=gone)

    try:
        return finish_attempt(harness, execute, env), isinstance(harness, _Claude) and harness.on_credits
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


def _row(node: Node, ctx: Context, choice: Pick, result: AttemptResult, *, at: float, seconds: float, on_credits: bool) -> usage.Row:
    summary, cls = result.summary, result.outcome.classification
    counts = summary.usage()
    refused = on_credits and not choice.license.credits
    limit = next((r for r in summary.rate_limits if r.exhausted), None)
    if limit is None and refused and summary.rate_limits:
        limit = summary.rate_limits[-1]  # the plan window that ran out: its reset is when the license opens again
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
        "answered_by": summary.model,
        "effort": choice.choice.effort,
        "why": choice.why,
        "state": result.outcome.state,
        "reason": result.outcome.reason,
        "exhaustion": exhaustion,
        "on_credits": on_credits,
        "window": limit.window if limit else None,
        "resets_at": limit.resets_at if limit else None,
        "input": counts.input if counts else None,
        "cached": counts.cached if counts else None,
        "output": counts.output if counts else None,
        "reasoning": counts.reasoning if counts else None,
        "requests": counts.requests if counts else None,
        "incomplete": counts.incomplete if counts else None,
        "cost_usd": summary.cost,
        "seconds": round(seconds, 3),
        "cli": summary.harness_version,
    }


def _outcome(result: AttemptResult) -> Outcome:
    if result.outcome.state == "done" and result.summary.res.get("usage_incomplete"):
        # Exit 0 with no result event: the run ended before it answered, and what it printed is raw stream, not an answer.
        return Outcome(ok=False, output="no result: the agent run ended without its result event")
    text = result.summary.text or result.outcome.detail or result.outcome.reason
    if result.outcome.state == "done":
        return Outcome(ok=True, output=text[-_TAIL:])
    head = f"{result.outcome.state}: {result.outcome.reason} "
    return Outcome(ok=False, output=head + text[-(_TAIL - len(head)) :])  # state and reason lead; only the text is cut from its tail
