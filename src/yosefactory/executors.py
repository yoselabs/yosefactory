"""Executors the runner can use today: a shell command in the slot. A gate node runs through blueprint and is read from its summary."""

from __future__ import annotations

import os
import re
import time
from typing import TYPE_CHECKING

from yosefactory import proc
from yosefactory.place import env_for
from yosefactory.runner import Context, Outcome
from yosefactory.unity.run import COMMAND as UNITY
from yosefactory.unity.run import node as unity_node
from yosefactory.verify import VerifyError, failure_report, verify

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
    exits 0, and its output (last 4000 characters) is the node's output. A command that runs past the node's ``timeout_s`` or
    cannot be started is a failed node, never an exception out of the run.
    """
    fill = {"{task}": ctx.task, "{slot}": str(ctx.slot), "{run}": ctx.run, "{home}": str(ctx.home or ctx.slot)}
    argv = tuple(_PLACEHOLDER.sub(lambda m: fill[m.group(0)], a) for a in node.argv)  # one pass: text put in is never filled again
    if argv == _GATE_ARGV:
        try:
            result = verify(ctx.slot, timeout=node.timeout_s, slot=ctx.slot)
        except VerifyError as err:  # no verdict is a failed node with the cause, never an exception out of the run
            return Outcome(ok=False, output=f"## gate: {err}\n{err.output}".rstrip())
        return Outcome(ok=result.ok, output=result.state if result.ok else failure_report(result))
    if argv[:1] == (UNITY,):  # a Unity check in the slot's project, set up by [unity] in yose.toml; never a program on PATH
        ok, output = unity_node(argv, ctx.slot, timeout=node.timeout_s, ambient=os.environ)
        return Outcome(ok=ok, output=output[-_TAIL:])
    env = env_for("tool", os.environ)
    started = time.monotonic()
    code, output = proc.run(argv, ctx.slot, env=env, timeout=node.timeout_s, slot=ctx.slot)
    if ctx.events:
        ctx.events.write(
            "tool",
            node=node.id,
            attempt=ctx.attempt,
            id=f"{node.id}-{ctx.attempt}",
            text=" ".join(argv),
            done=True,
            ok=code == 0,
            exit=code,
            ms=round((time.monotonic() - started) * 1000),
            out=output[-_TAIL:],
        )
    if code is None:
        note = f"\n(stopped: ran past its {node.timeout_s}s limit)"
        return Outcome(ok=False, output=output[-(_TAIL - len(note)) :] + note)
    return Outcome(ok=code == 0, output=output[-_TAIL:])
