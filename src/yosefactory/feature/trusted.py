from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING

from yosefactory.feature.gitrun import git

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["setting_on"]


def setting_on(repo: Path, base: str, table: str, key: str) -> bool:
    shown = git(repo, "show", f"{base or 'origin/main'}:yose.toml", check=False)
    if shown.returncode != 0:
        return False
    try:
        section = tomllib.loads(shown.stdout).get(table, {})
    except ValueError:
        return False
    return isinstance(section, dict) and section.get(key) is True
