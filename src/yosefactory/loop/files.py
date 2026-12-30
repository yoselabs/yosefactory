"""Small JSON files that are either whole or absent, kept by any-json-doc: written to a temporary name, synced, then renamed into place."""

from __future__ import annotations

from typing import TYPE_CHECKING

from any_json_doc import Doc

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["BUSY", "document"]

BUSY = 75  # the exit code of a launch that found its run alive already


def _object(data: object) -> dict[str, object]:
    if not isinstance(data, dict):
        msg = "not a JSON object"
        raise ValueError(msg)  # noqa: TRY004
    return {str(k): v for k, v in data.items()}


def document(path: Path) -> Doc[dict[str, object]]:
    """The JSON object in ``path``: ``get()`` is None when it is missing or not a whole object; ``write`` replaces it whole."""
    return Doc(path, _object, fsync=True)
