from __future__ import annotations

import json
from typing import TYPE_CHECKING

from yosefactory.feature.jsonx import parse_object
from yosefactory.feature.record import write_atomic

if TYPE_CHECKING:
    from yosefactory.feature.jsonx import Obj
    from yosefactory.feature.record import Record

__all__ = ["accept", "accepted", "mark_published", "published"]


def _read(record: Record, name: str) -> Obj:
    path = record.dir / name
    try:
        return parse_object(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except ValueError:
        return {}


def _write(record: Record, name: str, row: Obj) -> None:
    write_atomic(record.dir / name, json.dumps(row, indent=2, sort_keys=True) + "\n")


def accepted(record: Record) -> Obj:
    return _read(record, "accepted.json")


def accept(record: Record, tip: str, unshown: list[str], at: float) -> None:
    _write(record, "accepted.json", {"tip": tip, "unshown": unshown, "at": at})


def published(record: Record) -> Obj:
    return _read(record, "published.json")


def mark_published(record: Record, row: Obj) -> None:
    _write(record, "published.json", row)
