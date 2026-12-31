from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory import usage
from yosefactory.lowering import RECORDS

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["foreign", "parse_log", "remember", "trusted"]

_CONFIG = ".config/"


def _store(env: Mapping[str, str]) -> Path:
    base = Path(env["XDG_STATE_HOME"]) if env.get("XDG_STATE_HOME") else Path(env.get("HOME", "~")).expanduser() / ".local" / "state"
    return base / "yose" / "lowered-commits.jsonl"


def remember(commit: str, env: Mapping[str, str] = os.environ) -> None:
    usage.append(_store(env), {"commit": commit})


def trusted(env: Mapping[str, str] = os.environ) -> frozenset[str]:
    return frozenset(str(row.get("commit")) for row in usage.read(_store(env)))


def parse_log(listed: str) -> dict[str, list[str]]:
    blocks = (block.split("\n") for block in listed.split("\0") if block.strip())
    return {block[0]: [name for name in block[1:] if name] for block in blocks}


def foreign(changes: Mapping[str, Sequence[str]], known: frozenset[str]) -> list[str]:
    found: list[str] = []
    for commit, names in changes.items():
        config = [name for name in names if name.startswith(_CONFIG)]
        if not config:
            continue
        if commit not in known:
            found.extend(f"{name}: changed by {commit[:12]}, which the factory did not make as a lowering" for name in config)
        else:
            found.extend(
                f"{name}: changed by the lowering commit {commit[:12]}, which may change only the records"
                for name in config
                if name not in RECORDS
            )
    return found
