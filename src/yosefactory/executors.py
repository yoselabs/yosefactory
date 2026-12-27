"""Executors the runner can use today: a shell command in the slot. A gate node runs through blueprint and is read from its summary."""

from __future__ import annotations

import os
import re
import subprocess
import time
from typing import TYPE_CHECKING

from yosefactory.place import env_for
from yosefactory.runner import Context, Outcome
from yosefactory.verify import failure_report, verify

if TYPE_CHECKING:
    from any_workflow import Node

__all__ = ["shell"]

_TAIL = 4000
_GATE_ARGV = ("just", "check")
_PLACEHOLDER = re.compile(r"\{(?:task|slot|run|home)\}")


def shell(node: Node, ctx: Context) -> Outcome:
    """Run the node's ``argv`` in the slot with the ``tool`` environment; ``{task}``, ``{slot}``, ``{run}`` and ``{home}`` are filled in.

    ``{home}`` is the workflow's folder (the slot when the run has none): where a workflow keeps its check scripts.

    A node whose argv is ``just check`` is the repo's gate: it runs as blueprint's gate and a failure carries each failed step's
    log tail, with the ``check`` environment. Any other command is the workflow's own step: it is ok when it
    exits 0, and its output (last 4000 characters) is the node's output.
    """
    fill = {"{task}": ctx.task, "{slot}": str(ctx.slot), "{run}": ctx.run, "{home}": str(ctx.home or ctx.slot)}
    argv = tuple(_PLACEHOLDER.sub(lambda m: fill[m.group(0)], a) for a in node.argv)  # one pass: text put in is never filled again
    if argv == _GATE_ARGV:
        result = verify(ctx.slot)
        return Outcome(ok=result.ok, output=result.state if result.ok else failure_report(result))
    env = env_for("tool", os.environ)
    started = time.monotonic()
    done = subprocess.run(argv, cwd=ctx.slot, env=env, check=False, capture_output=True, text=True, timeout=node.timeout_s)
    if ctx.events:
        text = " ".join(argv)
        ctx.events.write(
            "tool",
            node=node.id,
            attempt=ctx.attempt,
            id=f"{node.id}-{ctx.attempt}",
            text=text,
            done=True,
            ok=done.returncode == 0,
            exit=done.returncode,
            ms=round((time.monotonic() - started) * 1000),
            out=(done.stdout + done.stderr)[-_TAIL:],
        )
    return Outcome(ok=done.returncode == 0, output=(done.stdout + done.stderr)[-_TAIL:])
