from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["RUN", "leaks", "tokens"]

RUN = 8
_TOKEN = re.compile(r"[a-z0-9']+")


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def _grams(words: list[str]) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + RUN]) for i in range(len(words) - RUN + 1)}


def leaks(text: str, sources: Iterable[str]) -> bool:
    mine = _grams(tokens(text))
    if not mine:
        return False
    return any(mine & _grams(tokens(source)) for source in sources)
