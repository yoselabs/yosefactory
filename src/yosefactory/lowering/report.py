from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.lowering import RECORDS, LoweringError, compare, read_record, test_file

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["changes", "section"]

type Edits = Callable[[str], tuple[int, int] | None]


def changes(read: Callable[[str], tuple[bytes | None, bytes | None]], edits: Edits) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for name in RECORDS:
        old, new = read(name)
        if old == new:
            continue
        if old is None or new is None:
            rows.append({"record": name, "text": f"{name}: CREATED OR DELETED; the owner decides this", "plain": False})
            continue
        try:
            entries = compare(name, read_record(name, old), read_record(name, new))
        except LoweringError as refused:
            rows.append(
                {
                    "record": name,
                    "text": f"{name}: CHANGED, NOT AS A PLAIN LOWERING ({refused.reason}); the owner decides this",
                    "plain": False,
                }
            )
            continue
        for entry in entries:
            row: dict[str, object] = {"record": name, "text": entry.text(), "plain": True}
            edited = edits(entry.path) if test_file(entry.path) else None
            if edited is not None:
                row["look"] = (
                    f"this change also edits {entry.path} (+{edited[0]} -{edited[1]} lines): read the test itself, "
                    "a lowered count proves nothing if the test was weakened"
                )
            rows.append(row)
    return rows


def section(read: Callable[[str], tuple[bytes | None, bytes | None]], edits: Edits = lambda _path: None) -> str:
    lines = [f"- {row['text']}" + (f"\n  - LOOK: {row['look']}" if "look" in row else "") for row in changes(read, edits)]
    if not lines:
        return ""
    head = (
        "## Recorded problem counts lowered\n\n"
        "The factory's own lowering, outside the agent's step; each count only fell, as the repository's own tools report.\n\n"
    )
    return head + "\n".join(lines) + "\n"
