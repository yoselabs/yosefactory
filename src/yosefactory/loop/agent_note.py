from __future__ import annotations

import os
import stat
from typing import TYPE_CHECKING

from yosefactory.loop.files import document
from yosefactory.loop.findings import parse_agent_notes

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["NAME", "collect"]

NAME = "found.json"
_LIMIT = 4096


def _yose_root(slot: Path) -> Path | None:
    return next((p for p in slot.parents if p.name == ".yose"), None)


def _read(folder: Path) -> str | None:
    directory = -1
    try:
        directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        fd = os.open(NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            return stream.read(_LIMIT + 1).decode("utf-8") if os.fstat(stream.fileno()).st_size <= _LIMIT else None
    except (OSError, ValueError):
        return None
    finally:
        if directory >= 0:
            os.close(directory)


def collect(slot: Path, run: str) -> str:
    root = _yose_root(slot)
    raw = _read(slot / ".yose")
    if root is None or raw is None:
        return "no note"
    target = root / "loop" / "runs" / run
    summary = parse_agent_notes(raw)
    if not target.is_dir() or target.is_symlink() or not summary:
        return "no note"
    try:
        document(target / "agent-findings.json").write({"summary": summary})
    except (OSError, ValueError, TypeError):
        return "no note"
    return "note kept"
