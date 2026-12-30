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
    return hashlib.sha256(task.encode()).hexdigest()[:12]


def cause_of(node: Node, output: str) -> tuple[str, ...]:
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
    names: list[object] = value if isinstance(value, list) else []
    return tuple(str(v)[:120] for v in names)
