from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from typing import TYPE_CHECKING

import any_yaml

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping
    from pathlib import Path

    from any_workflow import Node, Plan

__all__ = ["RECEIPTS", "check", "declared_budget", "pinned", "read_prompt", "receipts", "result_of", "retry_scope", "skips", "version_id"]

_WHEN = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9_.-]*)\s*(==|!=)\s*(\S(?:.*\S)?)\s*")
_HOME = re.compile(r"\{home\}/([^/{}]+)(/?)")
_IGNORED = ("__pycache__", ".DS_Store")
RECEIPTS = "--- receipts ---"
_RECEIPT = re.compile(r"receipt\t([a-z][a-z0-9_.]*)\t([0-9a-f]{7,64})")


def result_of(output: str) -> str:
    return next((line.strip() for line in reversed(output.splitlines()) if line.strip()), "")


def check(plan: Plan) -> None:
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
    if node.when:
        match = _WHEN.fullmatch(node.when)
        if match is None or match[1] not in outputs:
            return True
        if (result_of(outputs[match[1]]) == match[3]) != (match[2] == "=="):
            return True
    return bool(node.depends_on) and not node.final and all(dep in skipped for dep in node.depends_on)


def retry_scope(plan: Plan, target: str, *, failed: bool = False) -> set[str]:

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
    found: dict[str, str] = {}
    for step in plan.steps:
        lines = outputs.get(step.node.id, "").splitlines() if step.node.exec == "shell" else []
        if RECEIPTS in lines:
            last = len(lines) - 1 - lines[::-1].index(RECEIPTS)
            found.update((match[1], match[2]) for match in map(_RECEIPT.fullmatch, lines[last + 1 :]) if match)
    return found


def pinned(plan: Plan, home: Path) -> Plan:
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


def declared_budget(text: str) -> float | None:
    document = any_yaml.load_plain(text)
    defaults = document.get("defaults") if isinstance(document, dict) else None
    value = defaults.get("budget_usd") if isinstance(defaults, dict) else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def read_prompt(node: Node, folder: Path, *, home: bool) -> str:
    folder = folder.resolve()
    path = (folder / node.prompt).resolve()
    if not path.is_relative_to(folder):
        message = f"prompt {node.prompt!r} is outside {'the workflow folder' if home else 'the slot'}"
        raise ValueError(message)
    return path.read_text(encoding="utf-8")
