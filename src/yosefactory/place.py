"""Where a project's agents and checks run, and what environment each of them is given.

The project says where in ``yose.toml`` at its root::

    [run]
    where = "direct"   # as the user, on this machine (the default); or "sandbox"
    protect = false    # true: agents cannot read personal files (see DENY); off until tried on the Mac, never for Unity
    deny = []          # more paths for the list protect applies

``sandbox`` runs the agent's commands under Claude Code's own sandbox, which must start and cannot be switched off for one
command. The gate is not boxed yet: that waits for shelf to release any-sandbox. The setting is read from a git ref, never
from the slot: a run cannot loosen it for itself. Whatever the place, each role gets an allow-listed environment and never the
caller's whole one.

Neither is a boundary. A role still runs as the user and keeps ``HOME``, so it can read any file the user can (a key under
``~/.ssh``, another tool's saved login), and Claude Code's sandbox covers its shell commands, not its file tools. The lists
stop what is handed over by accident; only a box around the whole process stops what is taken on purpose.
"""

from __future__ import annotations

import json
import subprocess
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING

import child_env

from yosefactory.git_env import for_repo

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

__all__ = ["DENY", "FILE", "ROLES", "WHERE", "Place", "PlaceError", "claude_settings", "env_for", "load", "parse"]

FILE = "yose.toml"
WHERE = ("direct", "sandbox")

# Personal places an agent has no business reading. One list for every agent; ``deny`` in yose.toml adds to it.
DENY: tuple[str, ...] = (
    "~/.ssh",
    "~/.aws",
    "~/.gnupg",
    "~/.config/gh",
    "~/.config/gcloud",
    "~/.azure",
    "~/.netrc",
    "~/.npmrc",
    "~/.docker/config.json",
    "~/.claude/.credentials.json",
    "~/Library/Keychains",
    "~/Library/Application Support/Google/Chrome",
    "~/Library/Application Support/Firefox",
    "~/Library/Cookies",
    "~/Knowledge",
)

_BASE = ("PATH", "HOME", "USER", "LANG", "TMPDIR", "XDG_CONFIG_HOME", *child_env.NETWORK_NAMES)
# check: no credential variable, no ssh agent, and git without the user's config, so no credential helper answers it.
# tool: the workflow's own shell steps, which push today.
# agent: its login (Claude Code's folder or headless token, Codex's folder), and no ssh agent: publishing is a workflow
# step, not something the agent does.
ROLES: Mapping[str, tuple[str, ...]] = {
    "check": _BASE,
    "tool": (*_BASE, "SSH_AUTH_SOCK"),
    "agent": (*_BASE, "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CODEX_HOME"),
}

_NO_USER_GIT = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}


class PlaceError(Exception):
    """The project's place setting is unreadable or unknown, or the ref it is read from does not exist; nothing was started."""


@dataclass(frozen=True, slots=True)
class Place:
    """``install`` is the command that makes a fresh checkout ready to work in; empty means the factory picks one (``steps.install``)."""

    where: str = "direct"
    install: tuple[str, ...] = ()
    protect: bool = False
    deny: tuple[str, ...] = ()

    @property
    def denied(self) -> tuple[str, ...]:
        """The default list plus the project's own, without repeats."""
        return tuple(dict.fromkeys((*DENY, *self.deny)))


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
    protect = run.get("protect", False) if isinstance(run, dict) else None
    deny = run.get("deny", []) if isinstance(run, dict) else None
    if not isinstance(protect, bool) or not isinstance(deny, list) or not all(isinstance(d, str) and d for d in deny):
        message = f"{FILE}: [run] protect must be true or false and deny a list of paths"
        raise PlaceError(message)
    return Place(where, tuple(install), protect, tuple(deny))


def load(repo: Path, ref: str) -> Place:
    """The place ``repo`` sets at git ``ref`` (never the slot's working files); a ref without the file means ``direct``.

    A ref that does not resolve is a :class:`PlaceError`, not ``direct``: only a file that is really absent is a default.
    """
    found = subprocess.run(
        ("git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"), cwd=repo, env=for_repo(), check=False, capture_output=True
    )
    if found.returncode != 0:
        message = f"cannot read {FILE}: {ref!r} is not a commit in {repo}"
        raise PlaceError(message)
    listed = subprocess.run(
        ("git", "ls-tree", "--name-only", ref, "--", FILE), cwd=repo, env=for_repo(), check=True, capture_output=True, text=True
    )
    if not listed.stdout.strip():
        return Place()
    return parse(
        subprocess.run(("git", "show", f"{ref}:{FILE}"), cwd=repo, env=for_repo(), check=True, capture_output=True, text=True).stdout
    )


# Cost settings every agent launch gets unless the owner's own environment already sets them (Claude Code reads them; other
# agents ignore them). A long test log in one tool result is re-read from the cache on every later turn, so the cap on what a
# command may return pays on each turn after it; auto memory is the owner's personal notes, not the task's context.
AGENT_COST_ENV: Mapping[str, str] = {"BASH_MAX_OUTPUT_LENGTH": "15000", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}


def env_for(role: str, ambient: Mapping[str, str]) -> dict[str, str]:
    """The environment a ``role`` (``agent``, ``check`` or ``tool``) starts with: only its listed names of ``ambient``."""
    env = child_env.allow(ambient, ROLES[role], extra=_NO_USER_GIT if role == "check" else None)
    if role == "agent":
        for name, value in AGENT_COST_ENV.items():
            env.setdefault(name, ambient.get(name, value))
    return env


def claude_settings(place: Place) -> str:
    """The ``--settings`` JSON a Claude Code run gets in this place; empty when direct and not protected (it runs as the user set it up).

    Sandboxed or protected: its shell commands run in Claude Code's own sandbox, and a run fails when the sandbox cannot start.
    Protected adds the deny list: sandboxed commands cannot read it (``sandbox.filesystem.denyRead``), Claude's file tools are
    denied it (``Read`` rules) and reads outside the slot are blocked. A protected run cannot ask for an unsandboxed retry.
    """
    if place.where != "sandbox" and not place.protect:
        return ""
    settings: dict[str, object] = {"sandbox": {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False}}
    if place.protect:
        paths = place.denied
        settings["sandbox"] = {**settings["sandbox"], "filesystem": {"denyRead": list(paths)}}  # type: ignore[dict-item]
        settings["permissions"] = {"deny": [f"Read({p}/**)" for p in paths], "blockReadsOutsideWorkingDirectories": True}
    return json.dumps(settings)


def refuse_unprotected(place: Place, harness: str) -> None:
    """Raise ``ValueError`` when the project asks for protection and this agent cannot give it yet (only Claude Code can today).

    The deny list for the others waits for shelf any-sandbox; until then a run is refused, never started unprotected.
    """
    if place.protect and harness != "claude":
        message = f"{FILE} asks protect=true and {harness} cannot be protected yet (waits for shelf any-sandbox); not started"
        raise ValueError(message)
