"""The loop as a macOS login item, through shelf's launchd-agent: started at login, started again when it dies.

launchd restarts a loop that ends, so the installed loop runs with ``--service``: ``stop`` pauses it and ``start`` lets it go on.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import launchd_agent

from yosefactory.loop.config import load

if TYPE_CHECKING:
    from launchd_agent import Launchctl, LoginItemStatus

__all__ = ["install", "installed", "label", "uninstall"]

_TOOLS = ("git", "just", "uv", "gh", "claude", "codex", "bd")  # what a run shells out to; launchd's own PATH has none of them


def label(repo: Path) -> str:
    """One label per repo: its folder name, and a digest of the path so two checkouts of one name do not share it."""
    return f"dev.yose.loop.{repo.name}.{hashlib.sha256(str(repo).encode()).hexdigest()[:8]}"


def install(repo: Path, *, agents_dir: Path | None = None, run_launchctl: Launchctl = launchd_agent.run_launchctl) -> Path:
    """Write and load the login item for ``repo``; returns the plist. Settings come from ``<repo>/.yose/loop.toml``.

    Refused when that file names no workflow: the loop would end at once and launchd would start it again without end.
    """
    if not load(repo).workflow:
        message = f"set workflow in {repo / '.yose' / 'loop.toml'} first"
        raise ValueError(message)
    return launchd_agent.install(
        label=label(repo),
        argv=[sys.executable, "-m", "yosefactory.loop", "run", "--repo", str(repo), "--service"],
        env={"PATH": launchd_agent.launch_path(_TOOLS, os.environ), "HOME": str(Path.home())},
        log_path=repo / ".yose" / "loop" / "loop.log",
        agents_dir=agents_dir or launchd_agent.user_agents_dir(Path.home()),
        working_dir=repo,
        run_launchctl=run_launchctl,
    )


def uninstall(repo: Path, *, agents_dir: Path | None = None, run_launchctl: Launchctl = launchd_agent.run_launchctl) -> bool:
    """Unload the login item (launchd ends the loop with a signal, which stops its runs cleanly) and remove its plist."""
    return launchd_agent.uninstall(
        label(repo), agents_dir=agents_dir or launchd_agent.user_agents_dir(Path.home()), run_launchctl=run_launchctl
    )


def installed(repo: Path, *, agents_dir: Path | None = None, run_launchctl: Launchctl = launchd_agent.run_launchctl) -> LoginItemStatus:
    return launchd_agent.status(
        label(repo), agents_dir=agents_dir or launchd_agent.user_agents_dir(Path.home()), run_launchctl=run_launchctl
    )
