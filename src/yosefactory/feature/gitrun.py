from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from yosefactory import git_env

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["git"]


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(("git", *args), cwd=cwd, env=git_env.for_repo(), capture_output=True, text=True, check=check)
