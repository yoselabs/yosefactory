"""Readers for the runner's files. Each one only reads, tolerates a file that is missing or half-written, and reads forward."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["RUN_ID", "JournalRow", "JournalTail", "JsonlTail", "Row", "num", "read_from", "text"]

type Row = dict[str, object]

RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def num(row: Row, key: str) -> float | None:
    """A finite number the row reports, or ``None``: unknown is never zero, and NaN or infinity is not a reading."""
    value = row.get(key)
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return float(value) if ok else None


def text(row: Row, key: str) -> str:
    value = row.get(key)
    return value if isinstance(value, str) else ""


def read_from(path: Path, offset: int) -> tuple[int, list[Row]]:
    """Whole lines after ``offset``; a half-written last line waits for the next read, a damaged line is skipped."""
    try:
        with path.open("rb") as stream:
            stream.seek(offset)
            chunk = stream.read()
    except OSError:
        return offset, []
    end = chunk.rfind(b"\n") + 1
    rows: list[Row] = []
    for raw in chunk[:end].splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return offset + end, rows


@dataclass(slots=True)
class JsonlTail:
    """Follows one append-only JSON-lines file. A file that shrank was replaced: it is read again from the start."""

    path: Path
    offset: int = 0

    def poll(self) -> tuple[bool, list[Row]]:
        """(the file was replaced, the new rows)."""
        try:
            size = self.path.stat().st_size
        except OSError:
            size = 0
        replaced = size < self.offset
        if replaced:
            self.offset = 0
        self.offset, rows = read_from(self.path, self.offset)
        return replaced, rows


@dataclass(frozen=True, slots=True)
class JournalRow:
    """One journal entry in the UI contract's ``JournalEntry`` shape."""

    run: str
    stage: str
    version: str
    input: str
    value: str
    at: float

    def wire(self) -> Row:
        return {
            "run": self.run,
            "fingerprint": {"stage": self.stage, "version": self.version, "input": self.input},
            "value": self.value,
            "at": self.at,
        }


@dataclass(slots=True)
class JournalTail:
    """Follows the runner's SQLite journal read-only, by row id. It never creates the file or the table."""

    path: Path
    last_id: int = 0
    rows: list[JournalRow] = field(default_factory=list)

    def poll(self) -> list[JournalRow]:
        if not self.path.is_file():
            return []
        try:
            conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=1.0)
        except sqlite3.Error:
            return []
        try:
            found = conn.execute(
                "SELECT id, run, stage, version, input, value, at FROM journal WHERE id > ? ORDER BY id", (self.last_id,)
            ).fetchall()
        except sqlite3.Error:
            return []  # no table yet, or the writer holds it: the next poll reads it
        finally:
            conn.close()
        new = [JournalRow(str(r[1]), str(r[2]), str(r[3]), str(r[4]), str(r[5]), float(r[6])) for r in found]
        if found:
            self.last_id = int(found[-1][0])
        self.rows.extend(new)
        return new
