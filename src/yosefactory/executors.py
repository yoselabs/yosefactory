"""Executors the runner can use today: a shell command in the slot. A gate node runs through blueprint and is read from its summary."""

from __future__ import annotations

import json
import os
import re
import time
from typing import TYPE_CHECKING

from yosefactory import proc, repo_box
from yosefactory.place import env_for
from yosefactory.prior import gate
from yosefactory.runner import Context, Outcome

if TYPE_CHECKING:
    from any_workflow import Node

__all__ = ["proc", "shell"]

_TAIL = 4000
_GATE_ARGVS = (("just", "check"), ("uv", "run", "just", "check"))  # both mean the gate, which runs `verify.GATE`
_TASK_DATA = re.compile(r"(?:--[A-Za-z0-9][A-Za-z0-9_-]*=)?\{task\}")
_SCRIPT_OPTION = re.compile(r"(?:-[a-z]*[cerp][a-z]*|--(?:eval|evaluate|command|execute|expression|print|run))", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\{(?:task|slot|run|home)\}")


def shell(node: Node, ctx: Context) -> Outcome:
    """Run the node's ``argv`` in the slot with the ``tool`` environment; ``{task}``, ``{slot}``, ``{run}`` and ``{home}`` are filled in.

    ``{home}`` is the workflow's folder (the slot when the run has none): where a workflow keeps its check scripts.

    A node whose argv is ``just check`` or ``uv run just check`` is the repo's gate: it runs as blueprint's gate.
    A failure carries each failed step's
    log tail, with the ``check`` environment. Any other command is the workflow's own step: it is ok when it
    exits 0, and its output (last 4000 characters) is the node's output. A command that runs past the node's ``timeout_s`` or
    cannot be started is a failed node, never an exception out of the run.
    """
    for index, arg in enumerate(node.argv):
        if "{task}" in arg and (
            index == 0
            or not _TASK_DATA.fullmatch(arg)
            or _SCRIPT_OPTION.fullmatch(node.argv[index - 1])
            or _SCRIPT_OPTION.fullmatch(arg.split("=", 1)[0])
        ):
            return Outcome(
                ok=False,
                output='{task} must be a data argument, never a program or interpreter script. Use [bash, -c, \'echo "$1"\', _, "{task}"].',
            )
    fill = {"{task}": ctx.task, "{slot}": str(ctx.slot), "{run}": ctx.run, "{home}": str(ctx.home or ctx.slot)}
    argv = tuple(_PLACEHOLDER.sub(lambda m: fill[m.group(0)], a) for a in node.argv)  # one pass: text put in is never filled again
    if argv in _GATE_ARGVS:
        return gate(node, ctx)
    env = {**env_for("tool", os.environ), "YOSE_RECEIPTS": json.dumps(dict(ctx.receipts))}  # the checks' receipts, from the journal
    started = time.monotonic()
    code, output = repo_box.run(argv, ctx.slot, env=env, timeout=node.timeout_s, slot=ctx.slot, place=ctx.place, home=ctx.home)
    stopped = f"\n(stopped: ran past its {node.timeout_s}s limit)" if code is None else ""
    script = node.argv[1:2] if node.argv[0] in ("bash", "sh") else node.argv[:1]
    workflow_script = bool(script and script[0].startswith("{home}/"))
    note = "Ran as a plain step without a base comparison.\n" if node.kind == "gate" and not workflow_script else ""
    output = note + output[-(_TAIL - len(note) - len(stopped)) :] + stopped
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
            out=output,
        )
    return Outcome(ok=code == 0, output=output)
