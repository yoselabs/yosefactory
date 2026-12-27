"""The ``prompt`` executor (the one for a node of kind agent): one headless Claude Code run in the slot, through shelf's any-agent.

The node's ``prompt`` is a file in the slot (the repo's own), the task and the last failure are appended to it, and the run may edit
the slot. The run is ok when any-agent says it finished (``done``) and its result event was seen; its answer text is the
node's output.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from any_agent import ClaudeHarness, LaunchInputs, RunHooks, RunOutcome, finish_attempt, run

from yosefactory import writers
from yosefactory.runner import Context, Outcome

if TYPE_CHECKING:
    from any_agent.procs import Worker
    from any_workflow import Node

__all__ = ["agent", "compose"]

_KEEP = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "SSH_AUTH_SOCK", "XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR")
_TAIL = 4000


def compose(node: Node, ctx: Context) -> str:
    """The prompt: the node's prompt file, the task, what the nodes it depends on said and what the last attempt failed on.

    Only ``depends_on`` outputs go in: a prompt that repeated every earlier output would grow with the workflow.
    """
    path = (ctx.slot / node.prompt).resolve()
    if not path.is_relative_to(ctx.slot.resolve()):
        message = f"prompt {node.prompt!r} is outside the slot"
        raise ValueError(message)
    parts = [path.read_text(encoding="utf-8").strip(), f"## Task\n{ctx.task}"]
    parts += [f"## Output of {name}\n{text[-_TAIL:]}" for name, text in ctx.outputs.items() if name in node.depends_on and text.strip()]
    if ctx.feedback:
        parts.append(f"## The previous attempt failed (attempt {ctx.attempt - 1}); fix this\n{ctx.feedback}")
    return "\n\n".join(parts)


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return False
    return True


def agent(node: Node, ctx: Context) -> Outcome:
    """Run the node's prompt as one Claude Code run with the slot as its working folder."""
    try:
        prompt = compose(node, ctx)
    except (OSError, ValueError) as exc:  # a prompt that cannot be read fails the node before anything is launched
        return Outcome(ok=False, output=f"no launch: {exc}")
    env = {k: os.environ[k] for k in _KEEP if k in os.environ}
    harness = ClaudeHarness(env=env)
    inputs = LaunchInputs(
        exe="claude",
        cwd=str(ctx.slot),
        model=node.model,
        effort="",
        prompt=prompt,
        env=env,
        write=True,
        budget_usd=ctx.budget_usd,
    )

    started: list[int] = []

    def note(worker: Worker) -> None:
        started.append(worker.pgid)
        writers.note(ctx.slot, worker.pgid)  # the slot is in use for as long as this group lives, whatever happens to the runner

    def execute() -> RunOutcome:
        return run(harness, harness.launch_spec(inputs), float(node.timeout_s), RunHooks(started=note))

    try:
        result = finish_attempt(harness, execute, env)
    finally:
        for pgid in started:
            if not _group_alive(pgid):
                writers.forget(ctx.slot, pgid)
    if result.outcome.state == "done" and result.summary.res.get("usage_incomplete"):
        # Exit 0 with no result event: the run ended before it answered, and what it printed is raw stream, not an answer.
        return Outcome(ok=False, output="no result: the agent run ended without its result event")
    ok = result.outcome.state == "done"
    text = result.summary.text or result.outcome.detail or result.outcome.reason
    if ok:
        return Outcome(ok=True, output=text[-_TAIL:])
    head = f"{result.outcome.state}: {result.outcome.reason} "
    return Outcome(ok=False, output=head + text[-(_TAIL - len(head)) :])  # state and reason lead; only the text is cut from its tail
