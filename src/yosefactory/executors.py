"""Executors the runner can use today: a shell command in the slot. A gate node runs through blueprint and is read from its summary."""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING

from yosefactory import proc
from yosefactory.runner import Context, Outcome
from yosefactory.verify import VerifyError, failure_report, verify

if TYPE_CHECKING:
    from any_workflow import Node

__all__ = ["shell"]

_KEEP = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "SSH_AUTH_SOCK", "XDG_CONFIG_HOME")
_TAIL = 4000
_GATE_ARGV = ("just", "check")
_PLACEHOLDER = re.compile(r"\{(?:task|slot|run)\}")


def shell(node: Node, ctx: Context) -> Outcome:
    """Run the node's ``argv`` in the slot with a small environment; ``{task}``, ``{slot}`` and ``{run}`` are filled in.

    A node whose argv is ``just check`` is the repo's gate: it runs as blueprint's gate and a failure carries each failed step's
    log tail. Any other command is ok when it exits 0, and its output (last 4000 characters) is the node's output. A command that
    runs past the node's ``timeout_s`` or cannot be started is a failed node, never an exception out of the run.
    """
    fill = {"{task}": ctx.task, "{slot}": str(ctx.slot), "{run}": ctx.run}
    argv = tuple(_PLACEHOLDER.sub(lambda m: fill[m.group(0)], a) for a in node.argv)  # one pass: text put in is never filled again
    if argv == _GATE_ARGV:
        try:
            result = verify(ctx.slot, timeout=node.timeout_s, slot=ctx.slot)
        except VerifyError as err:  # no verdict is a failed node with the cause, never an exception out of the run
            return Outcome(ok=False, output=f"## gate: {err}\n{err.output}".rstrip())
        return Outcome(ok=result.ok, output=result.state if result.ok else failure_report(result))
    env = {k: os.environ[k] for k in _KEEP if k in os.environ}
    code, output = proc.run(argv, ctx.slot, env=env, timeout=node.timeout_s, slot=ctx.slot)
    if code is None:
        note = f"\n(stopped: ran past its {node.timeout_s}s limit)"
        return Outcome(ok=False, output=output[-(_TAIL - len(note)) :] + note)
    return Outcome(ok=code == 0, output=output[-_TAIL:])
