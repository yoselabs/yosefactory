from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING

from yosefactory import box
from yosefactory.adapters import AgentReport, Launch, adapter
from yosefactory.place import Place, claude_settings, env_for
from yosefactory.routing import DEFAULT, TIERS

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

__all__ = ["ClaudeAsk", "model_for"]

_MID = "mid"
_TIMEOUT_S = 900.0
_NO_TOOLS = ("Bash", "WebFetch", "WebSearch")


def _logins(home: Path) -> tuple[Path, ...]:
    return tuple(home / d for d in (".ssh", ".aws", ".gnupg", ".config/gh", ".codex", ".config/opencode", ".local/share/opencode", ".pi"))


type Start = Callable[[Launch, Mapping[str, str]], AgentReport]
type Guard = Callable[[Path, Place, Mapping[str, str]], box.Box | None]


def model_for(role: str) -> str:
    tier = DEFAULT.roles.get(role, _MID)
    if tier not in TIERS:
        tier = _MID
    return DEFAULT.licenses[0].models[tier][0].model


def _claude_start(launch: Launch, environ: Mapping[str, str]) -> AgentReport:
    return adapter("claude").start(launch, environ, base=env_for("agent", environ))


def _guard(cwd: Path, place: Place, environ: Mapping[str, str]) -> box.Box | None:
    return box.policy(cwd, place, "claude", "claude", environ)


def hardened_settings(place: Place, environ: Mapping[str, str]) -> str:
    """Return Claude's settings for a call whose prompt holds untrusted words: no shell, no web, no reading its own login.

    The prompts of the shaping and planning calls are self-contained, so the model needs only to answer. Without a shell or a
    web tool a hostile idea has no way to send anything out, and with the login files unreadable it has nothing worth sending.
    """
    settings = json.loads(claude_settings(place) or "{}")
    home = Path(environ.get("HOME", str(Path.home())))
    config = Path(environ.get("CLAUDE_CONFIG_DIR", str(home / ".claude")))
    deny = [*_NO_TOOLS, *(f"Read({p})" for p in (f"{config}/**", str(home / ".claude.json"), *(f"{d}/**" for d in _logins(home))))]
    permissions = settings.setdefault("permissions", {})
    permissions["deny"] = [*permissions.get("deny", []), *deny]
    return json.dumps(settings)


class ClaudeAsk:
    read_only = True
    budget_usd: float | None = None

    def __init__(self, cwd: Path, place: Place | None = None, environ: Mapping[str, str] | None = None) -> None:
        self.cwd = cwd
        self.place = place or Place()
        self.environ = os.environ if environ is None else environ
        self.start: Start = _claude_start
        self.guard: Guard = _guard
        self.spent_usd = 0.0
        self.unknown = 0
        self.seconds = 0.0

    def __call__(self, role: str, prompt: str) -> str:
        began = time.time()
        launch = Launch(
            cwd=self.cwd,
            prompt=prompt,
            model=model_for(role),
            timeout_s=_TIMEOUT_S,
            budget_usd=self.budget_usd,
            credits=False,
            place="sandbox" if self.place.where == "sandbox" or self.place.protect else "direct",
            settings=hardened_settings(self.place, self.environ),
            read_only=self.read_only,
            box=self.guard(self.cwd, self.place, self.environ),
        )
        result = self.start(launch, self.environ)
        self.seconds += time.time() - began
        if result.cost_usd is None:
            self.unknown += 1
        else:
            self.spent_usd += result.cost_usd
        if result.state != "done":
            message = f"agent run {result.state}: {result.reason} {(result.detail or result.text)[-300:]}".strip()
            raise RuntimeError(message)
        return result.text
