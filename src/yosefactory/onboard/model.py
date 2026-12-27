"""What onboarding passes between its stages: the commands it found, what running them showed, and what it concluded."""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["Canary", "Command", "Detection", "Finding", "Measurement", "Options", "Step", "TestRun", "Verdict"]


@dataclass(frozen=True, slots=True)
class Command:
    """One command and the file that made onboarding believe in it; ``runner`` names the test framework when it is known."""

    argv: tuple[str, ...]
    source: str
    runner: str = ""

    @property
    def text(self) -> str:
        return shlex.join(self.argv)


@dataclass(frozen=True, slots=True)
class Detection:
    """What reading the repository (running nothing) says about how to install, build and test it."""

    kinds: tuple[str, ...] = ()
    install: tuple[Command, ...] = ()
    build: Command | None = None
    test: Command | None = None
    others: tuple[tuple[str, Command], ...] = ()  # (phase, command) candidates that lost to a better source
    missing_tools: tuple[str, ...] = ()
    ci: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    locked: bool = True


@dataclass(frozen=True, slots=True)
class Options:
    """How hard to measure. ``wrap`` is put in front of every command (a sandbox); ``{dir}`` in it is the checkout."""

    runs: int = 3
    canaries: int = 3
    timeout_s: float = 900
    budget_s: float = 1800
    wrap: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Step:
    """One command as it ran. ``exit_code`` is None when it was killed at the timeout."""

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
    """One run of the test command: ``tests`` maps a test's id to passed, failed or skipped (empty when none could be read)."""

    __test__ = False  # not a pytest class

    step: Step
    tests: Mapping[str, str] = field(default_factory=dict)
    seconds_by_test: Mapping[str, float] = field(default_factory=dict)

    @property
    def failed(self) -> frozenset[str]:
        return frozenset(name for name, outcome in self.tests.items() if outcome == "failed")


@dataclass(frozen=True, slots=True)
class Canary:
    """A source file broken on purpose. ``noticed`` is None when the run could not be judged (it timed out)."""

    path: str
    noticed: bool | None
    how: str
    tests: int = 0  # how many tests that run reported


@dataclass(frozen=True, slots=True)
class Measurement:
    install: tuple[Step, ...] = ()
    build: Step | None = None
    runs: tuple[TestRun, ...] = ()
    canaries: tuple[Canary, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Finding:
    """One thing a person should know. ``severity``: blocker (not ready until fixed), warning or info."""

    severity: str
    code: str
    title: str
    detail: str = ""
    fix: str = ""


@dataclass(frozen=True, slots=True)
class Verdict:
    """``state``: ready | ready_with_baseline (runs, with known failures set aside) | not_ready | not_measured."""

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
