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
    """Copy ``ambient`` (the process environment by default) without Git's repository-local variables.

    A sandboxed step can stage a nested repository whose own config names programs, so the factory's git runs no hook and no
    fsmonitor, and does not look inside a submodule's worktree.
    """
    env = {k: v for k, v in (os.environ if ambient is None else ambient).items() if k not in _local_names()}
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    for name, value in (("core.fsmonitor", "false"), ("core.hooksPath", "/dev/null"), ("diff.ignoreSubmodules", "dirty")):
        env[f"GIT_CONFIG_KEY_{count}"] = name
        env[f"GIT_CONFIG_VALUE_{count}"] = value
        count += 1
    env["GIT_CONFIG_COUNT"] = str(count)
    return env
