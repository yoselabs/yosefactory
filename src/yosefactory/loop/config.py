from __future__ import annotations

import socket
import tomllib
from dataclasses import InitVar, dataclass, fields, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

__all__ = ["Config", "load"]


@dataclass(frozen=True, slots=True)
class Config:
    workflow: str = ""
    label: str = "factory"
    base: str = "origin/main"
    holder: str = ""
    max_parallel: int = 1
    budget_usd: float | None = None
    tick_s: float = 1.0
    poll_s: float = 30.0
    renew_s: float = 60.0
    stall_s: float = 1800.0
    max_run_s: float = 6 * 3600.0
    spawn_grace_s: float = 15.0
    kill_grace_s: float = 12.0
    backoff_s: float = 30.0
    max_crashes: int = 3
    max_launches: int = 20
    trip_after: int = 3
    _overrides: InitVar[Iterable[tuple[str, object]]] = ()

    def __post_init__(self, _overrides: Iterable[tuple[str, object]]) -> None:
        for name, value in _overrides:
            object.__setattr__(self, name, value)

    def named(self, remembered: str = "") -> Config:
        return self if self.holder else replace(self, holder=remembered or f"yose@{socket.gethostname()}")


def load(repo: Path, **given: object) -> Config:
    path = repo / ".yose" / "loop.toml"
    values: dict[str, object] = dict(tomllib.loads(path.read_text(encoding="utf-8"))) if path.is_file() else {}
    values.update({k: v for k, v in given.items() if v is not None})
    known = {f.name for f in fields(Config)}
    if unknown := sorted(set(values) - known):
        message = f"unknown loop setting: {', '.join(unknown)}"
        raise ValueError(message)
    return Config(_overrides=values.items())
