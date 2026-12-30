"""The repository's gate as a run's step, and the question a red gate raises before the agent is sent back: was it red already?

A gate that fails is run once more on the untouched base commit (the commit the runner recorded at its first lease), in a checkout
of its own. A failed step counts as "already failing" only when the same step fails there and everything it reports in the
slot is reported there too: the same failing tests where the log names tests, else the same lines. When every failed step is
like that, the agent cannot fix it and is not sent back: the node fails for good with "the repository was already failing"
and the list. A red gate is never turned green here, so nothing is published on it.

Anything that cannot be told (no base commit on record, the base checkout or its install fails, a step with no readable log,
a step that was not judged) is read as "not already failing": the run goes on as it did before.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from any_test_results import from_output

from yosefactory import proc, repo_box
from yosefactory.install import install_command
from yosefactory.place import env_for
from yosefactory.runner import Context, Outcome
from yosefactory.verify import GATE, GateResult, VerifyError, failure_report, verify

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from any_workflow import Node

    from yosefactory.place import Place

__all__ = ["ALREADY", "Base", "base_findings", "findings", "gate", "settle"]

ALREADY = "the repository was already failing"
_PYTEST = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.MULTILINE)
_TIMING = re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s|seconds?)\b")
_SHOWN = 5
_INSTALL_S = 1200
_EVENT_CHARS = 4000

#: What each failed step of the base commit's gate reported; ``None`` for a step whose log could not be read.
type Base = dict[str, frozenset[str] | None]
_KNOWN: dict[tuple[str, str], Base | None] = {}  # this process's memory only: a file would be the agent's to rewrite


def findings(text: str, root: Path) -> frozenset[str]:
    """What a step's log reports: the failing tests it names, else its lines with the checkout's path and timings taken out."""
    named = set(_PYTEST.findall(text)) | {name for name, (outcome, _) in from_output(text).items() if outcome == "failed"}
    if named:
        return frozenset(named)
    lines = (_TIMING.sub("", line.replace(str(root), ".")).strip() for line in text.splitlines())
    return frozenset(line for line in lines if line)


def _reported(result: GateResult, root: Path) -> Base:
    out: Base = {}
    for step in result.failed:
        path = Path(step.log) if step.log else None
        try:
            out[step.name] = findings(path.read_text(encoding="utf-8", errors="replace"), root) if path and not path.is_symlink() else None
        except OSError:
            out[step.name] = None
    return out


def base_findings(slot: Path, commit: str, place: Place, timeout: float | None) -> Base | None:
    """Run the gate on ``commit`` in a checkout of its own and return what each failed step reported; ``{}`` for a green gate.

    ``None`` when it could not be told: the checkout, its install or the gate itself did not run.
    """
    env = env_for("check", os.environ)
    scratch = Path(tempfile.mkdtemp(prefix="yose-base-")).resolve()
    work = scratch / "base"
    try:
        code, _ = proc.run(("git", "worktree", "add", "-q", "--detach", str(work), commit), slot, env=env, timeout=300)
        if code != 0:
            return None
        try:
            argv = install_command(place, work)
        except ValueError as exc:
            raise VerifyError(str(exc)) from exc
        if argv:
            code, output = repo_box.run(argv, work, env=env_for("tool", os.environ), timeout=_INSTALL_S, place=place)
            if code == 126:
                raise VerifyError(output)
            if code != 0:
                return None
        result = verify(work, base=commit, timeout=timeout, place=place)
        if result.unjudged or (not result.ok and not result.failed):
            return None
        return _reported(result, work)
    finally:
        proc.run(("git", "worktree", "remove", "--force", str(work)), slot, env=env, timeout=300)
        shutil.rmtree(scratch, ignore_errors=True)


def settle(result: GateResult, root: Path, base: Mapping[str, frozenset[str] | None] | None, commit: str = "") -> Outcome:
    """The node's outcome for a gate that is not green, given what the base commit's gate reported (``None``: not known)."""
    report = failure_report(result)
    if base is None or not result.failed or result.unjudged:
        return Outcome(ok=False, output=report)
    here = _reported(result, root)
    old: dict[str, frozenset[str]] = {}
    for name, seen in here.items():
        before = base.get(name)
        if seen is not None and before is not None and seen <= before:
            old[name] = seen
    if not old:
        return Outcome(ok=False, output=report)
    listed = "\n".join(f"- {name}: {_few(seen)}" for name, seen in old.items())
    where = f" (base commit {commit[:12]})" if commit else ""
    if len(old) == len(here):
        head = (
            f"{ALREADY}{where}: every failed gate step fails the same way on the untouched base commit, so another attempt "
            f"cannot fix it and nothing is published. Fix these in the repository first:\n{listed}"
        )
        return Outcome(ok=False, output=f"{head}\n\n{report}", final=True)
    note = f"## already failing on the untouched base commit{where}, not yours to fix:\n{listed}"
    return Outcome(ok=False, output=f"{report}\n\n{note}")


def _few(seen: frozenset[str]) -> str:
    first = sorted(seen)[:_SHOWN]
    more = len(seen) - len(first)
    return "; ".join(first) + (f"; and {more} more" if more else "")


def gate(node: Node, ctx: Context, *, base_of: Callable[[Path, str, Place, float | None], Base | None] = base_findings) -> Outcome:
    """The repository's own gate (``just check`` through blueprint) on the slot: each failed step's log tail is the failure."""
    outcome = _judged(node, ctx, base_of)
    if ctx.events:  # the verdict in the run's own record, so a reader of the events sees why a red gate ended the run
        text, shown = " ".join(GATE), outcome.output[-_EVENT_CHARS:]
        ctx.events.write(
            "tool", node=node.id, attempt=ctx.attempt, id=f"{node.id}-{ctx.attempt}", text=text, done=True, ok=outcome.ok, out=shown
        )
    return outcome


def _judged(node: Node, ctx: Context, base_of: Callable[[Path, str, Place, float | None], Base | None]) -> Outcome:
    try:
        result = verify(ctx.slot, base=ctx.base, timeout=node.timeout_s, slot=ctx.slot, place=ctx.place, home=ctx.home)
    except VerifyError as err:  # no verdict is a failed node with the cause, never an exception out of the run
        return Outcome(ok=False, output=f"## gate: {err}\n{err.output}".rstrip())
    if result.ok:
        return Outcome(ok=True, output=result.state)
    try:
        return settle(result, ctx.slot, _base(ctx, node, result, base_of), ctx.base)
    except VerifyError as err:
        return Outcome(ok=False, output=f"## base gate: {err}\n{err.output}".rstrip())


def _base(ctx: Context, node: Node, result: GateResult, base_of: Callable[[Path, str, Place, float | None], Base | None]) -> Base | None:
    commit = ctx.base
    if commit == "HEAD" or not commit or not result.failed or result.unjudged:
        return None
    key = (str(ctx.slot), commit)
    if key not in _KNOWN:
        _KNOWN[key] = base_of(ctx.slot, commit, ctx.place, node.timeout_s)
    return _KNOWN[key]
