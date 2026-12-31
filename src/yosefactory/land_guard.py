from __future__ import annotations

import re
import subprocess
from typing import TYPE_CHECKING

import git_porcelain
from any_lease import Leases

from yosefactory.git_env import for_repo

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from git_porcelain import Repo

__all__ = ["place", "require_own_clone"]


def place(url: str) -> str:
    rest = re.sub(r"^[a-z+]+://", "", url.strip())
    rest = re.sub(r"^[^/@]+@", "", rest)
    rest = re.sub(r"^([^/:]+):(?!\d+/)", r"\1/", rest)
    return rest.removesuffix("/").removesuffix(".git").casefold()


def require_own_clone(repo: Repo, root: Path, checkouts: Path) -> None:
    foreign = [w for w in repo.worktrees() if not w.is_main and not w.path.is_relative_to(checkouts)]
    if foreign or (root / ".yose" / "slots").exists():
        message = "this repository holds slots or other worktrees; landing runs only in a clone of its own"
        raise ValueError(message)
    fetch, push = repo.remote_urls("origin"), repo.remote_push_urls("origin")
    if len(fetch) != 1 or len(push) != 1 or place(fetch[0]) != place(push[0]):
        message = f"origin fetches from {', '.join(fetch)} and pushes to {', '.join(push)}; they must be one place"
        raise ValueError(message)


def run_clone(root: Path, ambient: Mapping[str, str]) -> Path:
    clone = root / ".yose" / "landing"
    env = for_repo({k: v for k, v in ambient.items() if k != "YOSE_LAND_SSH_KEY"})
    env.update(git_porcelain.hardened_env(env))
    repo = git_porcelain.RealRepo(root, ambient=env)
    (remote,) = repo.remote_urls("origin")
    with Leases(root / ".yose" / "leases").acquire("landing-clone", 1, timeout=60):
        if clone.is_symlink():
            message = "landing clone must not be a symlink"
            raise ValueError(message)
        if not clone.exists():
            subprocess.run(("git", "clone", "--no-local", "--", remote, str(clone)), env=env, check=True, capture_output=True)
        own = git_porcelain.RealRepo(clone, ambient=env)
        require_own_clone(own, clone, clone / ".yose" / "land")
        if own.remote_urls("origin") != (remote,):
            message = "landing clone belongs to a different origin"
            raise ValueError(message)
    return clone
