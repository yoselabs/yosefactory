from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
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
