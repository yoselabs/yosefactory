from __future__ import annotations

import os
import re
from dataclasses import replace
from types import MappingProxyType
from typing import TYPE_CHECKING

from yosefactory import bootstrap, proc, repo_box
from yosefactory.install import install_command, recipes
from yosefactory.loop.agent_note import collect
from yosefactory.place import env_for
from yosefactory.prior import gate
from yosefactory.publish import publish
from yosefactory.review import review
from yosefactory.runner import Context, Executor, Outcome

if TYPE_CHECKING:
    from pathlib import Path

    from any_workflow import Node, Plan

    from yosefactory.place import Place

__all__ = ["STEPS", "TYPES", "ask_owner", "install_command", "named", "preflight"]

_MODULE = "yosefactory.steps"
TYPES = ("bug", "feature", "refactor", "research", "chore")
_TYPE = re.compile(rf"^\s*type\s*:\s*({'|'.join(TYPES)})\s*$", re.IGNORECASE | re.MULTILINE)
_ANSWERED = "The owner answered:"


def install(node: Node, ctx: Context) -> Outcome:

    try:
        argv = install_command(ctx.place, ctx.slot)
    except ValueError as exc:
        return Outcome(ok=False, output=str(exc))
    if not argv:
        return Outcome(ok=True, output="nothing to install: no [run] install in yose.toml, no install or bootstrap recipe, no uv.lock")
    if argv == bootstrap.BOOTSTRAP and not ctx.place.install and bootstrap.is_ready(ctx.slot):
        return Outcome(ok=True, output="just bootstrap: already prepared for this slot (the run ran it before its steps)")
    code, output = repo_box.run(
        argv,
        ctx.slot,
        options=repo_box.LaunchOptions(
            env=env_for("tool", os.environ), timeout=node.timeout_s, slot=ctx.slot, place=ctx.place, home=ctx.home
        ),
    )
    note = "" if code is not None else f"\n(stopped: ran past its {node.timeout_s}s limit)"
    return Outcome(ok=code == 0, output=f"{output[-3000:]}{note}\n{' '.join(argv)}: {'ok' if code == 0 else 'failed'}")


def preflight(plan: Plan, place: Place, repo: Path) -> None:

    steps = [step.node for step in plan.steps if len(step.node.argv) > 1 and step.node.argv[0] == "just"]
    wanted = {node.id: node.argv[1] for node in steps if node.argv != ("just", "check")}
    if len(place.install) > 1 and place.install[0] == "just":
        wanted["[run] install"] = place.install[1]
    have = recipes(repo) if wanted else set()
    for where, recipe in wanted.items():
        if have and not recipe.startswith("-") and recipe not in have:
            message = f"{where} runs `just {recipe}`, but this repository's justfile has no recipe {recipe!r}; add it or change the step"
            raise ValueError(message)


def task_type(_node: Node, ctx: Context) -> Outcome:

    match = _TYPE.search(ctx.task)
    return Outcome(ok=True, output=match[1].lower() if match else "unknown")


def changed(_node: Node, ctx: Context) -> Outcome:

    code, output = proc.run(("git", "status", "--porcelain"), ctx.slot, env=env_for("check", os.environ), timeout=60, slot=ctx.slot)
    if code != 0:
        return Outcome(ok=False, output=output[-2000:])
    return Outcome(ok=True, output="changed" if output.strip() else "unchanged")


def agent_note(_node: Node, ctx: Context) -> Outcome:
    return Outcome(ok=True, output=collect(ctx.slot, ctx.run))


STEPS: MappingProxyType[str, Executor] = MappingProxyType(
    {
        "install": install,
        "gate": gate,
        "task_type": task_type,
        "changed": changed,
        "review": review,
        "publish": publish,
        "agent_note": agent_note,
    }
)


def named(node: Node, ctx: Context) -> Outcome:

    target, *args = node.call.split() or [""]
    module, _, name = target.partition(":")
    if args:
        if name != "publish":
            return Outcome(ok=False, output="only publish takes call arguments")
        node = replace(node, argv=tuple(args))
    step = STEPS.get(name) if module == _MODULE else None
    if step is None:
        return Outcome(
            ok=False, output=f"call {node.call!r}: not a factory step; the steps are {', '.join(f'{_MODULE}:{n}' for n in STEPS)}"
        )
    return step(node, ctx)


def ask_owner(node: Node, ctx: Context) -> Outcome:

    if _ANSWERED in ctx.feedback:
        return Outcome(ok=True, output=ctx.feedback.rsplit(_ANSWERED, 1)[1].strip())
    lines = [line.strip() for dep in node.depends_on for line in ctx.outputs.get(dep, "").splitlines() if line.strip()]
    options = lines.pop() if lines and lines[-1].startswith("OPTIONS:") else ""
    question = lines[-1] if lines else f"The run is at {node.id}. Go on?"
    return Outcome(ok=True, output=f"ASK-OWNER: {question}\n{options}".strip())
