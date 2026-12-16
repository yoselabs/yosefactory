"""The ``prompt`` executor (the one for a node of kind agent): one headless Claude Code run in the slot, through shelf's any-agent.

The node's ``prompt`` is a file in the slot (the repo's own), the task and the last failure are appended to it, and the run may edit
the slot. The run is ok when any-agent says it finished (``done``); its answer text is the node's output.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from any_agent import ClaudeHarness, LaunchInputs, RunOutcome, finish_attempt, run

from yosefactory.runner import Context, Outcome

if TYPE_CHECKING:
    from any_workflow import Node

__all__ = ["agent", "compose"]

_KEEP = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "SSH_AUTH_SOCK", "XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR")
_TAIL = 4000


def compose(node: Node, ctx: Context) -> str:
    """The prompt: the node's prompt file, the task, what earlier nodes said and what the last attempt failed on."""
    parts = [(ctx.slot / node.prompt).read_text(encoding="utf-8").strip(), f"## Task\n{ctx.task}"]
    parts += [f"## Output of {name}\n{text[-_TAIL:]}" for name, text in ctx.outputs.items() if text.strip()]
    if ctx.feedback:
        parts.append(f"## The previous attempt failed (attempt {ctx.attempt - 1}); fix this\n{ctx.feedback}")
    return "\n\n".join(parts)


def agent(node: Node, ctx: Context) -> Outcome:
    """Run the node's prompt as one Claude Code run with the slot as its working folder."""
    env = {k: os.environ[k] for k in _KEEP if k in os.environ}
    harness = ClaudeHarness(env=env)
    inputs = LaunchInputs(exe="claude", cwd=str(ctx.slot), model=node.model, effort="", prompt=compose(node, ctx), env=env, write=True)

    def execute() -> RunOutcome:
        return run(harness, harness.launch_spec(inputs), float(node.timeout_s))

    result = finish_attempt(harness, execute, env)
    ok = result.outcome.state == "done"
    text = result.summary.text or result.outcome.detail or result.outcome.reason
    return Outcome(ok=ok, output=text[-_TAIL:] if ok else f"{result.outcome.state}: {result.outcome.reason} {text}"[-_TAIL:])
