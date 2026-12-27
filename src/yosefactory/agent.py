"""The ``prompt`` executor (the one for a node of kind agent): one headless agent CLI run in the slot, through shelf's any-agent.

The node's ``prompt`` is a file in the slot (the repo's own), the task and the last failure are appended to it, and the run may edit
the slot. The run is ok when any-agent says it finished (``done``); its answer text is the node's output.

Routing picks the license, model and effort (:mod:`yosefactory.routing`). Every launch is a row in the usage ledger. A launch the
vendor refused for an exhausted window moves the node to the next license; with none open the node asks the runner to wait.
A license bills usage credits only when its ``credits`` is on: otherwise the launch is stopped at the first report of one.
"""

from __future__ import annotations

import json
import os
import time
from typing import TYPE_CHECKING, override

from any_agent import AttemptResult, ClaudeHarness, CodexHarness, LaunchInputs, RunOutcome, finish_attempt, run
from any_agent import Outcome as Classified

from yosefactory import usage
from yosefactory.routing import DEFAULT, Pick, Routes, Wait, pick, spare, tier_of
from yosefactory.runner import Context, Executor, Outcome

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from any_agent import Harness
    from any_agent.events import HarnessEvent
    from any_workflow import Node

__all__ = ["agent", "compose", "routed"]

_KEEP = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "SSH_AUTH_SOCK", "XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME")
_QUOTA_DAYS = 2
_TAIL = 4000


def compose(node: Node, ctx: Context) -> str:
    """The prompt: the node's prompt file, the task, what the nodes it depends on said and what the last attempt failed on.

    Only ``depends_on`` outputs go in: a prompt that repeated every earlier output would grow with the workflow.
    """
    parts = [(ctx.slot / node.prompt).read_text(encoding="utf-8").strip(), f"## Task\n{ctx.task}"]
    parts += [f"## Output of {name}\n{text[-_TAIL:]}" for name, text in ctx.outputs.items() if name in node.depends_on and text.strip()]
    if ctx.feedback:
        parts.append(f"## The previous attempt failed (attempt {ctx.attempt - 1}); fix this\n{ctx.feedback}")
    return "\n\n".join(parts)


def routed(routes: Routes = DEFAULT, ledger: Path | None = None, clock: Callable[[], float] = time.time) -> Executor:
    """The executor for ``routes``. ``ledger`` is the usage file; without one, exhaustion is remembered for this process only."""
    memory: list[usage.Row] = []

    def execute(node: Node, ctx: Context) -> Outcome:
        env = {k: os.environ[k] for k in _KEEP if k in os.environ}
        prompt = compose(node, ctx)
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


agent = routed()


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
        sandbox=(lic.sandbox or "workspace-write") if codex else "",
        budget_usd=None if codex else ctx.budget_usd,
    )
    result = finish_attempt(harness, lambda: _run(harness, inputs, float(node.timeout_s), stop_on_credits=not lic.credits), env)
    return result, isinstance(harness, _Claude) and harness.on_credits


def _run(harness: Harness, inputs: LaunchInputs, timeout: float, *, stop_on_credits: bool) -> RunOutcome:
    def gone() -> tuple[str, str] | None:
        if stop_on_credits and isinstance(harness, _Claude) and harness.on_credits:
            return "credit", "the plan began billing usage credits and this license does not allow them"
        return None

    return run(harness, harness.launch_spec(inputs), timeout, gone=gone)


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
    text = result.summary.text or result.outcome.detail or result.outcome.reason
    if result.outcome.state == "done":
        return Outcome(ok=True, output=text[-_TAIL:])
    head = f"{result.outcome.state}: {result.outcome.reason} "
    return Outcome(ok=False, output=head + text[-(_TAIL - len(head)) :])  # state and reason lead; only the text is cut from its tail
