"""Where a project's agents and checks run, and what environment each of them is given.

The project says where in ``yose.toml`` at its root::

    [run]
    where = "direct"   # as the user, on this machine (the default); or "sandbox"

``sandbox`` runs the agent's commands under Claude Code's own sandbox, which must start and cannot be switched off for one
command. The gate is not boxed yet: that waits for shelf to release any-sandbox. The setting is read from a git ref, never
from the slot: a run cannot loosen it for itself. Whatever the place, each role gets an allow-listed environment and never the
caller's whole one.
"""

from __future__ import annotations

import json
import subprocess
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING

import child_env

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

__all__ = ["FILE", "ROLES", "WHERE", "Place", "PlaceError", "claude_settings", "env_for", "load", "parse"]

FILE = "yose.toml"
WHERE = ("direct", "sandbox")

_BASE = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "XDG_CONFIG_HOME", *child_env.NETWORK_NAMES)
# check: no credential and no ssh agent, so a gate cannot push or publish. tool: the workflow's own shell steps, which push today.
# agent: its login (Claude Code's folder or headless token, Codex's folder), and no ssh agent: publishing is a workflow
# step, not something the agent does.
ROLES: Mapping[str, tuple[str, ...]] = {
    "check": _BASE,
    "tool": (*_BASE, "SSH_AUTH_SOCK"),
    "agent": (*_BASE, "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CODEX_HOME"),
}


class PlaceError(Exception):
    """The project's place setting is unreadable or unknown; nothing was started."""


@dataclass(frozen=True, slots=True)
class Place:
    """``install`` is the command that makes a fresh checkout ready to work in; empty means the factory picks one (``steps.install``)."""

    where: str = "direct"
    install: tuple[str, ...] = ()


def parse(text: str) -> Place:
    """The place a ``yose.toml`` names; a file without ``[run] where`` means ``direct``."""
    try:
        run = tomllib.loads(text).get("run", {})
    except tomllib.TOMLDecodeError as exc:
        message = f"{FILE} is not TOML ({exc})"
        raise PlaceError(message) from exc
    where = run.get("where", "direct") if isinstance(run, dict) else None
    if where not in WHERE:
        message = f"{FILE}: [run] where must be one of {', '.join(WHERE)}, not {where!r}"
        raise PlaceError(message)
    install = run.get("install", []) if isinstance(run, dict) else []
    if not isinstance(install, list) or not all(isinstance(part, str) and part for part in install):
        message = f'{FILE}: [run] install must be a command as a list of words, such as ["just", "bootstrap"]'
        raise PlaceError(message)
    return Place(where, tuple(install))


def load(repo: Path, ref: str) -> Place:
    """The place ``repo`` sets at git ``ref`` (the run's base, not the slot's working files); no file there means ``direct``."""
    shown = subprocess.run(("git", "show", f"{ref}:{FILE}"), cwd=repo, check=False, capture_output=True, text=True)
    return parse(shown.stdout) if shown.returncode == 0 else Place()


def env_for(role: str, ambient: Mapping[str, str]) -> dict[str, str]:
    """The environment a ``role`` (``agent``, ``check`` or ``tool``) starts with: only its listed names of ``ambient``."""
    return child_env.allow(ambient, ROLES[role])


def claude_settings(place: Place) -> str:
    """The ``--settings`` JSON a Claude Code run gets in this place; empty when direct (it runs as the user set it up).

    Sandboxed: its commands run in Claude Code's own sandbox; a run fails when the sandbox cannot start.
    """
    if place.where != "sandbox":
        return ""
    return json.dumps({"sandbox": {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False}})
