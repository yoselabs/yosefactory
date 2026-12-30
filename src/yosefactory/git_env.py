"""Git launched for a folder must not inherit a hook's repository selectors."""

from __future__ import annotations

import os
import subprocess
from functools import cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["for_repo"]


@cache
def _local_names() -> frozenset[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return frozenset(subprocess.check_output(("git", "rev-parse", "--local-env-vars"), env=env, text=True).split())


def for_repo(ambient: Mapping[str, str] | None = None) -> dict[str, str]:
    """Copy ``ambient`` (the process environment by default) without Git's repository-local variables."""
    return {k: v for k, v in (os.environ if ambient is None else ambient).items() if k not in _local_names()}
