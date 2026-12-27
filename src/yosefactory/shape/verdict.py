"""What the gate says about a record."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Finding", "TicketState", "Verdict"]


@dataclass(frozen=True, slots=True)
class Finding:
    rule: str
    where: str
    why: str


@dataclass(frozen=True, slots=True)
class TicketState:
    """``held`` while any decision in ``waits_on`` has no answer."""

    key: str
    state: str
    waits_on: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Verdict:
    findings: tuple[Finding, ...]
    tickets: tuple[TicketState, ...]
    asked: tuple[str, ...]
    parked: tuple[str, ...]
    reviewed: bool = False

    @property
    def ok(self) -> bool:
        return not self.findings
