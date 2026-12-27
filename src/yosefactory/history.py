"""The run history: one line per finished run, with the causes of its failed attempts as stable names, never as output text.

``.yose/history.jsonl`` is append-only and is the only thing the learning loop reads. A line says which task ran under which
workflow, how the run ended, which causes it hit (a retry that later recovered counts: it was paid for), and which lessons were
applied to it or held back from it. No model reads this file; it is counted, not summarized.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from any_workflow import Node

__all__ = ["DAY", "Record", "append", "cause_of", "read", "task_id"]

DAY = 86400.0
_FAILED_STEP = re.compile(r"^## ([a-z0-9._-]{1,40}): fail \(", re.IGNORECASE | re.MULTILINE)
_AGENT_HEAD = re.compile(r"^(failed|stopped|interrupted): ")


@dataclass(frozen=True, slots=True)
class Record:
    """One finished run. ``hits`` are ``node/cause`` names, each once. ``applied`` and ``held`` are lesson ids: what this run
    was given and what it was deliberately not given, so the two groups can be compared later."""

    run: str
    at: float
    task: str
    workflow: str
    state: str
    hits: tuple[str, ...] = ()
    base: str = ""
    cost_usd: float | None = None
    applied: tuple[str, ...] = ()
    held: tuple[str, ...] = ()

    @property
    def failed(self) -> bool:
        return self.state != "done"


def task_id(task: str) -> str:
    """A task's identity when the tracker gives none: a digest of its text. A retry of the same task is the same task."""
    return hashlib.sha256(task.encode()).hexdigest()[:12]


def cause_of(node: Node, output: str) -> tuple[str, ...]:
    """The stable names of a failed attempt: one per gate step that failed, or the state an agent run ended in.

    Two failures with different log text and timings but the same failed step are the same cause; a tool's output is
    never part of the name.
    """
    if node.kind == "gate":
        steps = sorted({name.lower() for name in _FAILED_STEP.findall(output)})
        return tuple(f"gate:{step}" for step in steps) or ("gate:other",)
    if node.kind == "agent":
        head = _AGENT_HEAD.match(output)
        return (f"agent:{head.group(1) if head else 'failed'}",)
    return ("tool:failed",)


def append(path: Path, record: Record) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")


def read(path: Path) -> list[Record]:
    """Every readable line, oldest first. A line that is not a run record is skipped: history is evidence, not control state."""
    if not path.exists():
        return []
    records: list[Record] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            raw = json.loads(line)
            record = _record(raw) if isinstance(raw, dict) else None
        except (ValueError, KeyError, TypeError):
            continue
        if record is not None and math.isfinite(record.at):
            records.append(record)
    return sorted(records, key=lambda r: r.at)


def _record(raw: dict[str, object]) -> Record:
    cost = raw.get("cost_usd")
    return Record(
        run=str(raw["run"]),
        at=float(str(raw["at"])),
        task=str(raw["task"]),
        workflow=str(raw["workflow"]),
        state=str(raw["state"]),
        hits=_names(raw.get("hits")),
        base=str(raw.get("base", "")),
        cost_usd=float(cost) if isinstance(cost, int | float) else None,
        applied=_names(raw.get("applied")),
        held=_names(raw.get("held")),
    )


def _names(value: object) -> tuple[str, ...]:
    return tuple(str(v)[:120] for v in value) if isinstance(value, list) else ()
