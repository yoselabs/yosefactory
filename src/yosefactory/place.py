from __future__ import annotations

import json
import subprocess
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeGuard

import child_env

from yosefactory.git_env import for_repo

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

__all__ = ["DENY", "FILE", "ROLES", "WHERE", "Place", "PlaceError", "claude_settings", "env_for", "load", "parse", "worker_settings"]

FILE = "yose.toml"
WHERE = ("direct", "sandbox")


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


ROLES: Mapping[str, tuple[str, ...]] = {
    "check": _BASE,
    "tool": (*_BASE, "SSH_AUTH_SOCK"),
    "agent": (*_BASE, "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CODEX_HOME"),
}

_NO_USER_GIT = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}


class PlaceError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Place:
    where: str = "direct"
    install: tuple[str, ...] = ()
    protect: bool = False
    deny: tuple[str, ...] = ()

    @property
    def denied(self) -> tuple[str, ...]:

        return tuple(dict.fromkeys((*DENY, *self.deny)))


def parse(text: str) -> Place:

    try:
        run: object = tomllib.loads(text).get("run", {})
    except tomllib.TOMLDecodeError as exc:
        message = f"{FILE} is not TOML ({exc})"
        raise PlaceError(message) from exc
    if isinstance(run, dict):
        fields: dict[str, object] = run
        run = fields
    where: object = run.get("where", "direct") if isinstance(run, dict) else None
    if where not in WHERE:
        message = f"{FILE}: [run] where must be one of {', '.join(WHERE)}, not {where!r}"
        raise PlaceError(message)
    install = run.get("install", []) if isinstance(run, dict) else []
    if not _words(install):
        message = f'{FILE}: [run] install must be a command as a list of words, such as ["just", "bootstrap"]'
        raise PlaceError(message)
    protect = run.get("protect", False) if isinstance(run, dict) else None
    deny = run.get("deny", []) if isinstance(run, dict) else None
    if not isinstance(protect, bool) or not _words(deny):
        message = f"{FILE}: [run] protect must be true or false and deny a list of paths"
        raise PlaceError(message)
    return Place(where, tuple(install), protect, tuple(deny))


def load(repo: Path, ref: str) -> Place:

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


AGENT_COST_ENV: Mapping[str, str] = {"BASH_MAX_OUTPUT_LENGTH": "15000", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}


def env_for(role: str, ambient: Mapping[str, str]) -> dict[str, str]:

    env = child_env.allow(ambient, ROLES[role], extra=_NO_USER_GIT if role == "check" else None)
    if role == "agent":
        for name, value in AGENT_COST_ENV.items():
            env.setdefault(name, ambient.get(name, value))
    return env


def claude_settings(place: Place) -> str:

    if place.where != "sandbox" and not place.protect:
        return ""
    sandbox = {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False}
    settings: dict[str, object] = {"sandbox": sandbox}
    if place.protect:
        paths = place.denied
        settings["sandbox"] = {**sandbox, "filesystem": {"denyRead": list(paths)}}
        settings["permissions"] = {"deny": [f"Read({p}/**)" for p in paths], "blockReadsOutsideWorkingDirectories": True}
    return json.dumps(settings)


def worker_settings(place: Place) -> str:
    """Return the settings every claude worker launches with: the place's own, and no way to switch itself to bypass mode."""
    settings: dict[str, object] = json.loads(claude_settings(place) or "{}")
    permissions = settings.get("permissions")
    settings["permissions"] = {**(permissions if isinstance(permissions, dict) else {}), "disableBypassPermissionsMode": "disable"}
    return json.dumps(settings)


def _words(value: object) -> TypeGuard[list[str]]:
    if not isinstance(value, list):
        return False
    entries: list[object] = value
    return all(isinstance(part, str) and part for part in entries)
