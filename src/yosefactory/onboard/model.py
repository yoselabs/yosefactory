from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["Canary", "Finding", "Measurement", "Options", "Step", "TestRun", "Verdict"]


@dataclass(frozen=True, slots=True)
class Options:
    runs: int = 3
    canaries: int = 3
    timeout_s: float = 900
    budget_s: float = 1800
    wrap: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Step:
    argv: tuple[str, ...]
    exit_code: int | None
    seconds: float
    log: str
    tail: str = ""

    @property
    def ok(self) -> bool:
        return self.exit_code == 0


@dataclass(frozen=True, slots=True)
class TestRun:
    __test__ = False

    step: Step
    tests: Mapping[str, str] = field(default_factory=dict)
    seconds_by_test: Mapping[str, float] = field(default_factory=dict)

    @property
    def failed(self) -> frozenset[str]:
        return frozenset(name for name, outcome in self.tests.items() if outcome == "failed")


@dataclass(frozen=True, slots=True)
class Canary:
    path: str
    noticed: bool | None
    how: str
    tests: int = 0


@dataclass(frozen=True, slots=True)
class Measurement:
    install: tuple[Step, ...] = ()
    build: Step | None = None
    runs: tuple[TestRun, ...] = ()
    canaries: tuple[Canary, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Finding:
    severity: str
    code: str
    title: str
    detail: str = ""
    fix: str = ""


@dataclass(frozen=True, slots=True)
class Verdict:
    state: str
    findings: tuple[Finding, ...]
    known_failing: tuple[str, ...] = ()
    flaky: tuple[str, ...] = ()
    tests: int = 0
    seconds: float = 0.0
    slowest: tuple[tuple[str, float], ...] = ()

    @property
    def blockers(self) -> tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.severity == "blocker")
