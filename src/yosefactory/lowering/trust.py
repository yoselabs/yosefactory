from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import git_porcelain

from yosefactory import usage
from yosefactory.git_env import for_repo
from yosefactory.lowering import RECORDS

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = ["exemption", "foreign", "parse_log", "remember", "trusted"]

_CONFIG = ".config/"
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _store(env: Mapping[str, str]) -> Path:
    base = Path(env["XDG_STATE_HOME"]) if env.get("XDG_STATE_HOME") else Path(env.get("HOME", "~")).expanduser() / ".local" / "state"
    return base / "yose" / "lowered-commits.jsonl"


def remember(commit: str, env: Mapping[str, str] = os.environ) -> None:
    usage.append(_store(env), {"commit": commit})


def trusted(env: Mapping[str, str] = os.environ) -> frozenset[str]:
    path = _store(env)
    if not path.is_file():
        return frozenset()
    found: set[str] = set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        for line in lines:
            row = json.loads(line)
            commit = row.get("commit") if isinstance(row, dict) else None
            if not isinstance(commit, str) or _SHA.fullmatch(commit) is None or set(row) != {"commit"}:
                return frozenset()
            found.add(commit)
    except (OSError, UnicodeError, ValueError):
        return frozenset()
    return frozenset(found)


def parse_log(listed: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for block in (b.split("\n") for b in listed.split("\0") if b.strip()):
        found.setdefault(block[0], []).extend(name for name in block[1:] if name)
    return found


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


def exemption(clone: Path, base: str, head: str, paths: tuple[str, ...]) -> frozenset[str]:
    records = frozenset(path for path in paths if path in RECORDS)
    if not records:
        return frozenset()
    env = for_repo()
    env.update(git_porcelain.hardened_env(env))
    done = subprocess.run(
        ("git", "log", "-m", "--no-renames", "--format=%x00%H", "--name-only", f"{base}..{head}", "--"),
        cwd=clone,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0 or foreign(parse_log(done.stdout), trusted()):
        return frozenset()
    return records
