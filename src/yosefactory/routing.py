"""Which license, model and effort an agent node runs on. Pure: no clock, no file but the routes file, no model decides.

A node asks for a tier (``tier:high``, ``tier:mid``, ``tier:low``) through its ``model`` or, when that is the workflow default,
through its ``role``. A license is one paid plan behind one CLI; each maps the tiers to its own model and effort. Licenses are tried
in the order of the routes file. A license whose window is exhausted is skipped until the reset the vendor reported.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from any_workflow import Node

__all__ = ["DEFAULT", "TIERS", "Choice", "License", "Pick", "Routes", "Wait", "load_routes", "pick", "routes_path", "spare", "tier_of"]

TIERS = ("high", "mid", "low")
_PREFIX = "tier:"
_DEFAULT_TIER = "mid"
_WEEK_MINUTES = 10080
_PROGRAM = re.compile(r"[A-Za-z0-9._-]*")
_HARNESSES = ("claude", "codex", "opencode", "pi")  # the agents yosefactory.adapters can launch through any-agent
_SANDBOXES = ("", "read-only", "workspace-write", "danger-full-access")


def routes_path(env: Mapping[str, str]) -> Path:
    """The owner's routes file: ``$XDG_CONFIG_HOME/yose/routes.toml``, else ``~/.config/yose/routes.toml``.

    Never inside a repository: a run works in a slot under ``<repo>/.yose``, and a file it can reach must not name the next
    run's program, sandbox or credits.
    """
    base = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else Path(env.get("HOME", "~")).expanduser() / ".config"
    return base / "yose" / "routes.toml"


@dataclass(frozen=True, slots=True)
class Choice:
    model: str
    effort: str = ""


@dataclass(frozen=True, slots=True)
class License:
    """One paid plan behind one CLI. ``harness`` is the agent CLI; ``exe`` is the program, the harness's own name when empty.

    A tier lists its models in order of preference: a model whose own weekly cap is exhausted hands over to the next one.
    ``credits`` says whether a launch may go on once the plan starts billing usage credits; off unless the routes file turns it on.
    """

    name: str
    harness: str
    models: Mapping[str, tuple[Choice, ...]]
    exe: str = ""
    sandbox: str = ""  # codex: read-only | workspace-write | danger-full-access
    credits: bool = False


@dataclass(frozen=True, slots=True)
class Routes:
    """``roles`` maps a node's role to a tier. A node on its third attempt or later goes one tier up (``escalate_from``).

    A first license that resets within ``wait_under_s`` is waited for, since a switch throws its warm prompt cache away. With every
    license exhausted the run waits, unless the wait is longer than ``max_wait_s``: then the node goes one tier down where one is open.
    """

    licenses: tuple[License, ...]
    roles: Mapping[str, str] = field(default_factory=dict)
    escalate_from: int = 3
    wait_under_s: int = 900
    max_wait_s: int = 6 * 3600
    retry_unknown_s: int = 1800  # an exhausted window that named no reset is tried again after this


@dataclass(frozen=True, slots=True)
class Pick:
    license: License
    choice: Choice
    tier: str
    why: str


@dataclass(frozen=True, slots=True)
class Wait:
    until: float
    why: str


DEFAULT = Routes(
    licenses=(
        License(
            name="claude",
            harness="claude",
            models={
                "high": (Choice("opus", "high"), Choice("fable", "high")),  # Fable has a weekly cap of its own: spare capacity
                "mid": (Choice("sonnet", "medium"),),
                "low": (Choice("haiku"),),
            },
        ),
    ),
    roles={"shape": "high", "plan": "high", "review": "high", "implement": "mid", "reflect": "low", "summarize": "low"},
)


def tier_of(node: Node, routes: Routes, attempt: int) -> tuple[str, Choice | None]:
    """The tier the node asks for, or the exact model it pins (then the tier is empty and no license is switched)."""
    asked = node.model
    if asked and not asked.startswith(_PREFIX):
        return "", Choice(asked)
    named = asked.removeprefix(_PREFIX)
    by_role = routes.roles.get(node.role, "")
    tier = by_role if by_role and named in ("", _DEFAULT_TIER) else named or _DEFAULT_TIER
    if tier not in TIERS:
        message = f"node {node.id}: unknown tier {tier!r}; one of {', '.join(TIERS)}"
        raise ValueError(message)
    if attempt >= routes.escalate_from and tier != TIERS[0]:
        tier = TIERS[TIERS.index(tier) - 1]
    return tier, None


def spare(used_percent: float, window_minutes: int, resets_at: float | None, now: float) -> bool:
    """Whether a weekly window will expire with quota left: three quarters of it gone and usage a quarter or more behind the clock."""
    if resets_at is None or window_minutes < _WEEK_MINUTES:
        return False
    elapsed = 1 - (resets_at - now) / (window_minutes * 60)
    return 0.75 <= elapsed <= 1 and used_percent <= elapsed * 100 - 25


def pick(routes: Routes, tier: str, blocked: Mapping[str, float], now: float, spare_on: Collection[str] = ()) -> Pick | Wait:
    """The first license open for ``tier``. ``blocked`` maps a license name, or ``name/model``, to the time it opens again.

    ``spare_on`` names licenses whose weekly window is about to expire unused: a mid node runs one tier up there.
    """

    earliest = 0.0
    for want in TIERS[TIERS.index(tier) :]:
        found = _offers(routes, want, blocked, now, spare_on)
        if not found:
            continue
        first, _, _, until = found[0]
        if want == tier and 0 < until - now <= routes.wait_under_s:
            return Wait(until, f"{first.name} resets soon; waiting keeps its prompt cache")
        for lic, choice, got, closed in found:
            if not closed:
                why = "first open license" if lic is first else f"{first.name} is exhausted"
                why += (
                    "" if got == tier else f"; tier {tier} ran as {got}" + (" (spare weekly quota)" if want == tier else " (wait too long)")
                )
                return Pick(lic, choice, got, why)
        soonest = min(f[3] for f in found)
        earliest = min(earliest or soonest, soonest)
        if soonest - now <= routes.max_wait_s:
            break
    if not earliest:
        message = f"no license offers tier {tier!r}"
        raise ValueError(message)
    return Wait(earliest, f"every license for tier {tier} is exhausted")


def _offers(
    routes: Routes, want: str, blocked: Mapping[str, float], now: float, spare_on: Collection[str]
) -> list[tuple[License, Choice, str, float]]:
    """Every (license, model) for the tier in order, with the tier it runs as and when it opens (0 = open now)."""
    out: list[tuple[License, Choice, str, float]] = []
    for lic in routes.licenses:
        got = "high" if want == "mid" and lic.name in spare_on and "high" in lic.models else want
        for choice in lic.models.get(got, ()):
            until = max(blocked.get(lic.name, 0.0), blocked.get(f"{lic.name}/{choice.model}", 0.0))
            out.append((lic, choice, got, until if until > now else 0.0))
    return out


def _choices(raw: object) -> tuple[Choice, ...]:
    items = raw if isinstance(raw, list) else [raw]
    return tuple(Choice(str(m["model"]), str(m.get("effort", ""))) for m in items)


def load_routes(path: Path) -> Routes:
    """Read a routes file (TOML): ``[[license]]`` tables in order of preference, an optional ``[roles]`` table and the waits.

    A tier is one ``{ model, effort }`` table or a list of them. ``credits = true`` on a license lets it bill usage credits."""
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    licenses = tuple(
        License(
            name=str(item["name"]),
            harness=str(item["harness"]),
            models={tier: _choices(m) for tier, m in item["models"].items()},
            exe=str(item.get("exe", "")),
            sandbox=str(item.get("sandbox", "")),
            credits=bool(item.get("credits", False)),
        )
        for item in raw["license"]
    )
    if not licenses:
        message = f"{path}: no [[license]]"
        raise ValueError(message)
    for lic in licenses:
        if not _PROGRAM.fullmatch(lic.exe) or lic.sandbox not in _SANDBOXES or lic.harness not in _HARNESSES:
            message = (
                f"{path}: license {lic.name!r}: exe is a bare program name, sandbox one of {_SANDBOXES[1:]}, harness one of {_HARNESSES}"
            )
            raise ValueError(message)
    waits = {k: int(raw[k]) for k in ("escalate_from", "wait_under_s", "max_wait_s", "retry_unknown_s") if k in raw}
    return Routes(licenses=licenses, roles={str(k): str(v) for k, v in raw.get("roles", DEFAULT.roles).items()}, **waits)
