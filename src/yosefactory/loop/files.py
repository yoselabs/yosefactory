from __future__ import annotations

from typing import TYPE_CHECKING

from any_json_doc import Doc

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["BUSY", "document"]

BUSY = 75


def _object(data: object) -> dict[str, object]:
    if not isinstance(data, dict):
        msg = "not a JSON object"
        raise ValueError(msg)
    entries: dict[object, object] = data
    return {str(k): v for k, v in entries.items()}


def document(path: Path) -> Doc[dict[str, object]]:
    return Doc(path, _object, fsync=True)
