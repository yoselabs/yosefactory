"""Steps coded in the factory, which a workflow calls by name: ``exec: python`` with ``call: yosefactory.steps:<name>``, and ``kind: ask``.

A named step is for what a script in the workflow's folder cannot do: it needs the factory's own parts (the gate's verdict, the
owner's answer). Each one is a plain executor. Only names in :data:`STEPS` can be called: a workflow file cannot make the factory
import a module of its choosing.
"""

from __future__ import annotations

import os
import re
from types import MappingProxyType
from typing import TYPE_CHECKING

from yosefactory import proc
from yosefactory.place import env_for
from yosefactory.review import review
from yosefactory.runner import Context, Executor, Outcome
from yosefactory.verify import VerifyError, failure_report, verify

if TYPE_CHECKING:
    from pathlib import Path

    from any_workflow import Node, Plan

    from yosefactory.place import Place

__all__ = ["STEPS", "TYPES", "ask_owner", "install_command", "named", "preflight"]

_MODULE = "yosefactory.steps"
TYPES = ("bug", "feature", "refactor", "research", "chore")
_TYPE = re.compile(rf"^\s*type\s*:\s*({'|'.join(TYPES)})\s*$", re.IGNORECASE | re.MULTILINE)
_ANSWERED = "The owner answered:"


def gate(node: Node, ctx: Context) -> Outcome:
    """The repository's own gate (``just check`` through blueprint): each failed step's log tail is the failure."""
    try:
        result = verify(ctx.slot, timeout=node.timeout_s, slot=ctx.slot)
    except VerifyError as err:
        return Outcome(ok=False, output=f"## gate: {err}\n{err.output}".rstrip())
    return Outcome(ok=result.ok, output=result.state if result.ok else failure_report(result))


def recipes(folder: Path) -> set[str]:
    """The recipes ``just`` offers in ``folder`` (imports included); empty when there is no justfile or no ``just``."""
    code, output = proc.run(("just", "--summary"), folder, env=env_for("check", os.environ), timeout=60)
    return set(output.split()) if code == 0 else set()


def install_command(place: Place, folder: Path) -> tuple[str, ...]:
    """How this project makes a checkout ready: ``[run] install`` of its ``yose.toml``, else the first of ``just install``,
    ``just bootstrap`` and ``uv sync`` that the checkout has; empty when it has none of them (nothing to install)."""
    if place.install:
        return place.install
    have = recipes(folder)
    for recipe in ("install", "bootstrap"):
        if recipe in have:
            return ("just", recipe)
    return ("uv", "sync") if (folder / "uv.lock").is_file() else ()


def install(node: Node, ctx: Context) -> Outcome:
    """Make the slot ready to work in, with the project's own command (:func:`install_command`)."""
    argv = install_command(ctx.place, ctx.slot)
    if not argv:
        return Outcome(ok=True, output="nothing to install: no [run] install in yose.toml, no install or bootstrap recipe, no uv.lock")
    code, output = proc.run(argv, ctx.slot, env=env_for("tool", os.environ), timeout=node.timeout_s, slot=ctx.slot)
    note = "" if code is not None else f"\n(stopped: ran past its {node.timeout_s}s limit)"
    return Outcome(ok=code == 0, output=f"{output[-3000:]}{note}\n{' '.join(argv)}: {'ok' if code == 0 else 'failed'}")


def preflight(plan: Plan, place: Place, repo: Path) -> None:
    """Refuse, before a slot is leased, a run whose commands name a ``just`` recipe the repository does not have.

    Checked in the repository's own checkout: the workflow's ``[just, <recipe>]`` steps and a ``just`` command in ``[run] install``.
    A repository whose recipes cannot be listed (no justfile, no ``just``) is not judged here: the step itself will say.
    """
    steps = [step.node for step in plan.steps if len(step.node.argv) > 1 and step.node.argv[0] == "just"]
    wanted = {node.id: node.argv[1] for node in steps if node.argv != ("just", "check")}  # the gate runs through blueprint
    if len(place.install) > 1 and place.install[0] == "just":
        wanted["[run] install"] = place.install[1]
    have = recipes(repo) if wanted else set()
    for where, recipe in wanted.items():
        if have and not recipe.startswith("-") and recipe not in have:
            message = f"{where} runs `just {recipe}`, but this repository's justfile has no recipe {recipe!r}; add it or change the step"
            raise ValueError(message)


def task_type(_node: Node, ctx: Context) -> Outcome:
    """What kind of work the task says it is: its ``type: <kind>`` line (the type a shaped ticket carries), else ``unknown``."""
    match = _TYPE.search(ctx.task)
    return Outcome(ok=True, output=match[1].lower() if match else "unknown")


def changed(_node: Node, ctx: Context) -> Outcome:
    """``changed`` when an earlier step left anything in the slot that git sees, else ``unchanged``."""
    code, output = proc.run(("git", "status", "--porcelain"), ctx.slot, env=env_for("check", os.environ), timeout=60, slot=ctx.slot)
    if code != 0:
        return Outcome(ok=False, output=output[-2000:])
    return Outcome(ok=True, output="changed" if output.strip() else "unchanged")


STEPS: MappingProxyType[str, Executor] = MappingProxyType(
    {"install": install, "gate": gate, "task_type": task_type, "changed": changed, "review": review}
)


def named(node: Node, ctx: Context) -> Outcome:
    """The ``python`` executor: run the factory step the node's ``call`` names. An unknown name fails the node, nothing is imported."""
    module, _, name = node.call.partition(":")
    step = STEPS.get(name) if module == _MODULE else None
    if step is None:
        return Outcome(
            ok=False, output=f"call {node.call!r}: not a factory step; the steps are {', '.join(f'{_MODULE}:{n}' for n in STEPS)}"
        )
    return step(node, ctx)


def ask_owner(node: Node, ctx: Context) -> Outcome:
    """The executor of a ``kind: ask`` node: put a question to the owner; the run stops as ``waiting`` until it is answered.

    The question is the last line the nodes it depends on printed (so a script or an agent words it), and a line
    ``OPTIONS: a | b`` after it names the answers to pick from. The asking itself is the factory's one path for it
    (``serve.hooks.asking``, which wraps this executor): the reply ends in ``ASK-OWNER:``, the run waits without its lease, and
    when it is started again the answer arrives as feedback. The answer is then this node's output, so a later ``when`` can
    branch on it.
    """
    if _ANSWERED in ctx.feedback:
        return Outcome(ok=True, output=ctx.feedback.rsplit(_ANSWERED, 1)[1].strip())
    lines = [line.strip() for dep in node.depends_on for line in ctx.outputs.get(dep, "").splitlines() if line.strip()]
    options = lines.pop() if lines and lines[-1].startswith("OPTIONS:") else ""
    question = lines[-1] if lines else f"The run is at {node.id}. Go on?"
    return Outcome(ok=True, output=f"ASK-OWNER: {question}\n{options}".strip())
