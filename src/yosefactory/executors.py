"""Executors the runner can use today: a shell command in the slot, or a function of this program named by the node's ``call``.

A gate node runs through blueprint and is read from its summary.
"""

from __future__ import annotations

import importlib
import os
import re
import subprocess
from typing import TYPE_CHECKING

from yosefactory.runner import Context, Outcome
from yosefactory.verify import failure_report, verify

if TYPE_CHECKING:
    from any_workflow import Node

__all__ = ["python", "shell"]

_KEEP = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "SSH_AUTH_SOCK", "XDG_CONFIG_HOME")
_TAIL = 4000
_GATE_ARGV = ("just", "check")
_PLACEHOLDER = re.compile(r"\{(?:task|slot|run)\}")


def shell(node: Node, ctx: Context) -> Outcome:
    """Run the node's ``argv`` in the slot with a small environment; ``{task}``, ``{slot}`` and ``{run}`` are filled in.

    A node whose argv is ``just check`` is the repo's gate: it runs as blueprint's gate and a failure carries each failed step's
    log tail. Any other command is ok when it exits 0, and its output (last 4000 characters) is the node's output.
    """
    fill = {"{task}": ctx.task, "{slot}": str(ctx.slot), "{run}": ctx.run}
    argv = tuple(_PLACEHOLDER.sub(lambda m: fill[m.group(0)], a) for a in node.argv)  # one pass: text put in is never filled again
    if argv == _GATE_ARGV:
        result = verify(ctx.slot)
        return Outcome(ok=result.ok, output=result.state if result.ok else failure_report(result))
    env = {k: os.environ[k] for k in _KEEP if k in os.environ}
    done = subprocess.run(argv, cwd=ctx.slot, env=env, check=False, capture_output=True, text=True, timeout=node.timeout_s)
    return Outcome(ok=done.returncode == 0, output=(done.stdout + done.stderr)[-_TAIL:])


def python(node: Node, ctx: Context) -> Outcome:
    """Run the node's ``call`` (``module:function``): an executor of its own, given the node and the context."""
    module, _, name = node.call.partition(":")
    outcome = getattr(importlib.import_module(module), name)(node, ctx)
    if not isinstance(outcome, Outcome):
        message = f"node {node.id}: {node.call} returned {type(outcome).__name__}, not an Outcome"
        raise TypeError(message)
    return outcome
