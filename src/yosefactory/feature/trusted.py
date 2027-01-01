from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING

from yosefactory.feature.basis import BaseUnreadableError, fetch_base, tracking
from yosefactory.feature.gitrun import git

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["setting_on"]

_EVERY_S = 60.0


def setting_on(repo: Path, base: str, table: str, key: str) -> bool:
    try:
        fetch_base(repo, base, every=_EVERY_S)
    except BaseUnreadableError:
        pass
    try:
        ref = tracking(base)
    except BaseUnreadableError:
        return False
    shown = git(repo, "show", f"{ref}:yose.toml", check=False)
    if shown.returncode != 0:
        return False
    try:
        section = tomllib.loads(shown.stdout).get(table, {})
    except ValueError:
        return False
    return isinstance(section, dict) and section.get(key) is True
