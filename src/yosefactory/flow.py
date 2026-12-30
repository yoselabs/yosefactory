"""What a workflow file may say beyond a straight line of steps: a branch on an earlier step's result, and its version.

A branch is a node's ``when``: ``<node> == <word>`` or ``<node> != <word>``. The result of a node is the last line of its output
that is not blank, so a script or a named step decides a branch by what it prints last. The version of a workflow is one digest
over the workflow file, the prompts it names and every file in the folders its commands run scripts from: two runs with the same
version id were instructed and judged by the same bytes.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping
    from pathlib import Path

    from any_workflow import Node, Plan

__all__ = ["RECEIPTS", "check", "pinned", "receipts", "result_of", "retry_scope", "skips", "version_id"]

_WHEN = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9_.-]*)\s*(==|!=)\s*(\S(?:.*\S)?)\s*")
_HOME = re.compile(r"\{home\}/([^/{}]+)(/?)")
_IGNORED = ("__pycache__", ".DS_Store")
RECEIPTS = "--- receipts ---"
_RECEIPT = re.compile(r"receipt\t([a-z][a-z0-9_.]*)\t([0-9a-f]{7,64})")


def result_of(output: str) -> str:
    """The word a node ended on: the last line of its output that is not blank."""
    return next((line.strip() for line in reversed(output.splitlines()) if line.strip()), "")


def check(plan: Plan) -> None:
    """Refuse a ``when`` that cannot be decided: not ``<node> == <word>`` or ``!=``, or about a node that may not have run yet."""
    by_id = {step.node.id: step.node for step in plan.steps}
    for step in plan.steps:
        node = step.node
        if not node.when:
            continue
        match = _WHEN.fullmatch(node.when)
        if match is None:
            message = f"node {node.id}: when {node.when!r} is not '<node> == <word>' or '<node> != <word>'"
            raise ValueError(message)
        if match[1] not in _ancestors(node.id, by_id):
            message = f"node {node.id}: when is about {match[1]!r}, which is not a node this one depends on"
            raise ValueError(message)


def skips(node: Node, outputs: Mapping[str, str], skipped: Collection[str]) -> bool:
    """True when ``node`` is not on the branch the run took.

    Its own ``when`` is false (a condition about a skipped node is false either way), or every node it depends on was skipped. A
    node with one dependency that ran is where branches join, and runs. A ``final`` node is only ever skipped by its own ``when``.
    """
    if node.when:
        match = _WHEN.fullmatch(node.when)
        if match is None or match[1] not in outputs:
            return True
        if (result_of(outputs[match[1]]) == match[3]) != (match[2] == "=="):
            return True
    return bool(node.depends_on) and not node.final and all(dep in skipped for dep in node.depends_on)


def retry_scope(plan: Plan, target: str, *, failed: bool = False) -> set[str]:
    """Nodes to revisit after a retry, including checks of shared slot files.

    Shell and named steps can judge the slot without consuming a dependency output (the shipped scope/proof/review scripts
    do this). Keep their existing rerun behaviour, as well as agents with an explicit role. Only unrelated plain work agents
    are reusable. Once the run has failed, ordinary nodes cannot run again, so their outputs and branch decisions stay valid.
    """
    affected = {target}
    after_target = False
    for step in plan.steps:
        node = step.node
        after_target = after_target or node.id == target
        if after_target and (node.exec != "prompt" or node.kind != "agent" or node.role):
            affected.add(node.id)
        if affected.intersection(node.depends_on):
            affected.add(node.id)
    if failed:
        affected.intersection_update(step.node.id for step in plan.steps if step.node.final)
    return affected


def receipts(plan: Plan, outputs: Mapping[str, str]) -> dict[str, str]:
    """What the run's checks have recorded so far: a commit id or a file digest per key, a later check's word over an earlier one's.

    Only a ``shell`` step that passed can record, and only on ``receipt<TAB>key<TAB>value`` lines after the last marker line of its
    output: whatever it printed before (test output, file names, a report: text the worker controls) is not read. An agent's reply
    is never read. The values come from the journal, so the worker has no file to rewrite; a check gets them as ``YOSE_RECEIPTS``.
    """
    found: dict[str, str] = {}
    for step in plan.steps:
        lines = outputs.get(step.node.id, "").splitlines() if step.node.exec == "shell" else []
        if RECEIPTS in lines:
            last = len(lines) - 1 - lines[::-1].index(RECEIPTS)
            found.update((match[1], match[2]) for match in map(_RECEIPT.fullmatch, lines[last + 1 :]) if match)
    return found


def pinned(plan: Plan, home: Path) -> Plan:
    """``plan`` with its digest widened from the workflow file alone to everything in ``home`` that instructs or judges a run.

    That is each prompt file a node names, each file an ``argv`` names as ``{home}/<file>``, and every file under a folder an
    ``argv`` reaches into as ``{home}/<folder>/...`` (a script sources its neighbours, so the whole folder counts). A named file
    that is missing is part of the digest as missing. Steps coded in the factory are versioned by the factory's own commit.
    """
    files: dict[str, str] = {}
    for step in plan.steps:
        if step.node.prompt:
            files[step.node.prompt] = _digest(home / step.node.prompt)
        for arg in step.node.argv:
            for name, is_folder in _HOME.findall(arg):
                for path in _files(home / name) if is_folder else (home / name,):
                    files[path.relative_to(home).as_posix()] = _digest(path)
    whole = hashlib.sha256(plan.digest.encode())
    for name in sorted(files):
        whole.update(f"\n{name}\0{files[name]}".encode())
    return replace(plan, digest=whole.hexdigest()[: max(len(plan.digest), 12)])


def version_id(plan: Plan) -> str:
    """What a run and an experiment record as "which workflow": ``<name>@<version>+<digest>``."""
    return f"{plan.name}@{plan.version}+{plan.digest}"


def _files(folder: Path) -> Iterator[Path]:
    if not folder.is_dir():
        return
    for path in sorted(folder.rglob("*")):
        if path.is_file() and not any(part in _IGNORED for part in path.parts):
            yield path


def _digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return "missing"


def _ancestors(node_id: str, by_id: Mapping[str, Node]) -> set[str]:
    seen: set[str] = set()
    todo = list(by_id[node_id].depends_on)
    while todo:
        name = todo.pop()
        if name not in seen and name in by_id:
            seen.add(name)
            todo.extend(by_id[name].depends_on)
    return seen
