"""Small JSON files that are either whole or absent: written to a temporary name, synced, then renamed into place."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["BUSY", "read_json", "write_json"]

BUSY = 75  # the exit code of a launch that found its run alive already


def read_json(path: Path) -> dict[str, object] | None:
    """The object in ``path``, or None when it is missing or not a whole JSON object."""
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {str(k): v for k, v in raw.items()} if isinstance(raw, dict) else None


def write_json(path: Path, value: dict[str, object]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as out:
        json.dump(value, out)
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(path)
