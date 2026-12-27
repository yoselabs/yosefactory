"""Which tier an agent node asks for, and the owner's routes. The catalogue, the licenses and the pick are shelf's any-route.

A node asks for a tier (``tier:high``, ``tier:mid``, ``tier:low``) through its ``model`` or, when that is the workflow default,
through its ``role``; a literal ``model`` pins the node. The factory's own setting rides in the same routes file:
``escalate_from``.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from any_route import TIERS, License, Routes, routes_from, up

if TYPE_CHECKING:
    from collections.abc import Mapping

    from any_route import Model
    from any_workflow import Node

__all__ = ["DEFAULT", "HARNESSES", "Config", "load_routes", "routes_path", "tier_of"]

HARNESSES = ("claude", "codex")  # the providers the factory can launch; any other license is never ready
_PREFIX = "tier:"
_DEFAULT_TIER = "mid"
_SANDBOXES = ("", "read-only", "workspace-write", "danger-full-access")
_ROLES = {"shape": "high", "plan": "high", "review": "high", "implement": "mid", "reflect": "low", "summarize": "low"}


@dataclass(frozen=True, slots=True)
class Config:
    """The routes, whose ``roles`` map a node's role to a tier, and the factory's own rule: a node on its third attempt or later
    goes one tier up (``escalate_from``)."""

    routes: Routes
    escalate_from: int = 3


# One Claude plan, no paid overage; a long wait may step a node one tier down. The catalogue's Codex models need a codex license.
DEFAULT = Config(Routes(licenses=(License("claude", "claude"),), step_down=True, roles=_ROLES))


def routes_path(env: Mapping[str, str]) -> Path:
    """The owner's routes file: ``$XDG_CONFIG_HOME/yose/routes.toml``, else ``~/.config/yose/routes.toml``.

    Never inside a repository: a run works in a slot under ``<repo>/.yose``, and a file it can reach must not name the next
    run's program, sandbox or credits.
    """
    base = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else Path(env.get("HOME", "~")).expanduser() / ".config"
    return base / "yose" / "routes.toml"


def tier_of(node: Node, config: Config, attempt: int) -> tuple[str, Model | None]:
    """The tier the node asks for, or the exact model it pins (then the tier is empty and nothing is switched)."""
    asked = node.model
    if asked and not asked.startswith(_PREFIX):
        return "", config.routes.catalog.resolve(asked, HARNESSES)
    named = asked.removeprefix(_PREFIX)
    by_role = config.routes.roles.get(node.role, "")
    tier = by_role if by_role and named in ("", _DEFAULT_TIER) else named or _DEFAULT_TIER
    if tier not in TIERS:
        message = f"node {node.id}: unknown tier {tier!r}; one of {', '.join(TIERS)}"
        raise ValueError(message)
    return (up(tier) if attempt >= config.escalate_from else tier), None


def load_routes(path: Path) -> Config:
    """Read the routes file (TOML): any-route's ``[[license]]``, ``[tiers]`` and waits, plus ``[roles]`` and ``escalate_from``.

    ``step_down`` is on unless the file turns it off; without ``[roles]`` the factory's own apply. any-route refuses a program
    that is not a bare name; the sandbox is checked here.
    """
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    escalate_from = raw.pop("escalate_from", 3)
    if type(escalate_from) is not int:
        message = f"{path}: escalate_from is a whole number"
        raise ValueError(message)
    routes = routes_from({"step_down": True, "roles": _ROLES} | raw)
    for lic in routes.licenses:
        if lic.sandbox not in _SANDBOXES:
            message = f"{path}: license {lic.name!r}: sandbox is one of {_SANDBOXES[1:]}"
            raise ValueError(message)
    return Config(routes, escalate_from)
