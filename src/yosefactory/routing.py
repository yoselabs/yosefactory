from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from any_workflow import Node

__all__ = [
    "DEFAULT",
    "TIERS",
    "Choice",
    "License",
    "Pick",
    "Routes",
    "Wait",
    "any_open",
    "check_tiers",
    "load_routes",
    "pick",
    "routes_path",
    "spare",
    "tier_of",
]

TIERS = ("high", "mid", "low")
_PREFIX = "tier:"
_DEFAULT_TIER = "mid"
_WEEK_MINUTES = 10080
_SPARE_ELAPSED_SHARE = 0.75
_PROGRAM = re.compile(r"[A-Za-z0-9._-]*")
_HARNESSES = ("claude", "codex", "opencode", "pi")
_SANDBOXES = ("", "read-only", "workspace-write", "danger-full-access")
_AUTHS = ("subscription", "api_key")
_KEY_NAME = re.compile(r"[A-Z][A-Z0-9_]*")


def routes_path(env: Mapping[str, str]) -> Path:
    base = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else Path(env.get("HOME", "~")).expanduser() / ".config"
    return base / "yose" / "routes.toml"


@dataclass(frozen=True, slots=True)
class Choice:
    model: str
    effort: str = ""


@dataclass(frozen=True, slots=True)
class License:
    name: str
    harness: str
    models: Mapping[str, tuple[Choice, ...]]
    exe: str = ""
    sandbox: str = ""
    credits: bool = False
    auth: str = "subscription"
    api_key_env: str = "ANTHROPIC_API_KEY"


@dataclass(frozen=True, slots=True)
class Routes:
    licenses: tuple[License, ...]
    roles: Mapping[str, str] = field(default_factory=dict)
    escalate_from: int = 3
    wait_under_s: int = 900
    max_wait_s: int = 6 * 3600
    retry_unknown_s: int = 1800


@dataclass(frozen=True, slots=True)
class Pick:
    license: License
    choice: Choice
    tier: str
    why: str
    resume: str | None = None


@dataclass(frozen=True, slots=True)
class Wait:
    until: float
    why: str
    plans: tuple[str, ...] = ()


DEFAULT = Routes(
    licenses=(
        License(
            name="claude",
            harness="claude",
            models={
                "high": (Choice("opus", "high"), Choice("fable", "high")),
                "mid": (Choice("sonnet", "medium"),),
                "low": (Choice("haiku"),),
            },
        ),
    ),
    roles={"shape": "high", "plan": "high", "review": "high", "implement": "mid", "reflect": "low", "summarize": "low"},
)


def tier_of(node: Node, routes: Routes, attempt: int) -> tuple[str, Choice | None]:
    asked = node.model
    if asked and not asked.startswith(_PREFIX):
        return "", Choice(asked)
    named = asked.removeprefix(_PREFIX)
    by_role = routes.roles.get(node.role, "")
    tier = by_role if by_role and named in {"", _DEFAULT_TIER} else named or _DEFAULT_TIER
    if tier not in TIERS:
        message = f"node {node.id}: unknown tier {tier!r}; one of {', '.join(TIERS)}"
        raise ValueError(message)
    if attempt >= routes.escalate_from and tier != TIERS[0]:
        tier = TIERS[TIERS.index(tier) - 1]
    return tier, None


def spare(used_percent: float, window_minutes: int, resets_at: float | None, now: float) -> bool:
    if resets_at is None or window_minutes < _WEEK_MINUTES:
        return False
    elapsed = 1 - (resets_at - now) / (window_minutes * 60)
    return _SPARE_ELAPSED_SHARE <= elapsed <= 1 and used_percent <= elapsed * 100 - 25


def pick(routes: Routes, tier: str, blocked: Mapping[str, float], now: float, spare_on: Collection[str] = ()) -> Pick | Wait:

    earliest = 0.0
    shut: dict[str, None] = {}
    for want in TIERS[TIERS.index(tier) :]:
        found = _offers(routes, want, blocked, now, spare_on)
        if not found:
            continue
        first, _, _, until = found[0]
        if want == tier and 0 < until - now <= routes.wait_under_s:
            return Wait(until, f"{first.name} resets soon; waiting keeps its prompt cache", (first.name,))
        for lic, choice, got, closed in found:
            if not closed:
                why = "first open license" if lic is first else f"{first.name} is exhausted"
                why += (
                    "" if got == tier else f"; tier {tier} ran as {got}" + (" (spare weekly quota)" if want == tier else " (wait too long)")
                )
                return Pick(lic, choice, got, why)
        shut.update(dict.fromkeys(lic.name for lic, _, _, closed in found if closed))
        soonest = min(f[3] for f in found)
        earliest = min(earliest or soonest, soonest)
        if soonest - now <= routes.max_wait_s:
            break
    if not earliest:
        message = f"no license offers tier {tier!r}"
        raise ValueError(message)
    return Wait(earliest, f"every license for tier {tier} is exhausted", tuple(shut))


def any_open(routes: Routes, blocked: Mapping[str, float], now: float) -> bool:
    """Say whether some license still has a model that is not closed: a plan out of quota must not hold the others back."""
    return any(
        max(blocked.get(lic.name, 0.0), blocked.get(f"{lic.name}/{choice.model}", 0.0)) <= now
        for lic in routes.licenses
        for choices in lic.models.values()
        for choice in choices
    )


def _offers(
    routes: Routes, want: str, blocked: Mapping[str, float], now: float, spare_on: Collection[str]
) -> list[tuple[License, Choice, str, float]]:
    out: list[tuple[License, Choice, str, float]] = []
    for lic in routes.licenses:
        got = "high" if want == "mid" and lic.name in spare_on and "high" in lic.models else want
        for choice in lic.models.get(got, ()):
            until = max(blocked.get(lic.name, 0.0), blocked.get(f"{lic.name}/{choice.model}", 0.0))
            out.append((lic, choice, got, until if until > now else 0.0))
    return out


def _choices(raw: dict[str, object] | list[dict[str, object]]) -> tuple[Choice, ...]:
    items = raw if isinstance(raw, list) else [raw]
    return tuple(Choice(str(m["model"]), str(m.get("effort", ""))) for m in items)


def load_routes(path: Path) -> Routes:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    licenses = tuple(
        License(
            name=str(item["name"]),
            harness=str(item["harness"]),
            models={tier: _choices(m) for tier, m in item["models"].items()},
            exe=str(item.get("exe", "")),
            sandbox=str(item.get("sandbox", "")),
            credits=bool(item.get("credits", False)),
            auth=str(item.get("auth", "subscription")),
            api_key_env=str(item.get("api_key_env", "ANTHROPIC_API_KEY")),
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
    for lic in licenses:
        _check_auth(path, lic)
    waits = {k: int(raw[k]) for k in ("escalate_from", "wait_under_s", "max_wait_s", "retry_unknown_s") if k in raw}
    return Routes(licenses=licenses, roles={str(k): str(v) for k, v in raw.get("roles", DEFAULT.roles).items()}, **waits)


def _check_auth(path: Path, lic: License) -> None:
    if lic.auth not in _AUTHS or not _KEY_NAME.fullmatch(lic.api_key_env):
        message = f"{path}: license {lic.name!r}: auth is one of {_AUTHS} and api_key_env an upper-case variable name"
        raise ValueError(message)
    if lic.auth == "api_key" and lic.harness != "claude":
        message = f'{path}: license {lic.name!r}: auth = "api_key" is built for the claude harness only'
        raise ValueError(message)
    if lic.auth == "api_key" and not lic.credits:
        message = f"{path}: license {lic.name!r}: an API key bills every token; say so with credits = true"
        raise ValueError(message)


def check_tiers(nodes: Collection[Node], routes: Routes) -> list[str]:
    problems: list[str] = []
    for node in nodes:
        for attempt in (1, routes.escalate_from):
            try:
                tier, pinned = tier_of(node, routes, attempt)
            except ValueError as exc:
                problems.append(str(exc))
                break
            if pinned is None and not any(lic.models.get(want) for lic in routes.licenses for want in TIERS[TIERS.index(tier) :]):
                problems.append(f"node {node.id}: no license offers tier {tier!r} or a lower one (attempt {attempt})")
    return list(dict.fromkeys(problems))
