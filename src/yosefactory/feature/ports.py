from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from any_tracker import Dispatch, Graph
    from any_tracker import Tracker as TrackerPort

    from yosefactory.feature.model import Point

__all__ = [
    "Artifact",
    "Ask",
    "Builder",
    "Event",
    "Evidence",
    "EvidenceStatus",
    "Integrator",
    "Item",
    "Pager",
    "Prover",
    "Run",
    "Status",
    "Tasks",
]

type EvidenceStatus = Literal["proven", "failed", "stale", "unproven", "waived", "needs_look"]
type Ask = Callable[[str, str], str]


@dataclass(frozen=True, slots=True)
class Item:
    key: str
    title: str
    acceptance: str
    body: str
    labels: tuple[str, ...]
    needs: tuple[str, ...]
    parent: str = ""
    closed: bool = False


@dataclass(frozen=True, slots=True)
class Tasks:
    tracker: TrackerPort
    graph: Graph
    dispatch: Dispatch


@dataclass(frozen=True, slots=True)
class Run:
    task: str
    n: int
    state: Literal["running", "built", "failed"]
    head: str = ""
    started_from: str = ""
    cost_usd: float = 0.0
    report_ref: str = ""
    run_id: str = ""
    changed: str = ""


class Builder(Protocol):
    def runs(self, task: str, /) -> Sequence[Run]: ...

    def running(self) -> int: ...

    def start(self, task: Item, base: str, notes: Sequence[str], /) -> Run: ...


@dataclass(frozen=True, slots=True)
class Event:
    seq: int
    kind: str
    task: str = ""
    head: str = ""
    tip: str = ""
    tree: str = ""
    ref: str = ""
    suspects: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Status:
    tip: str
    queue: tuple[str, ...] = ()
    paused: bool = False
    suspects: tuple[str, ...] = ()
    tree: str = ""
    complete: bool = False


class Integrator(Protocol):
    def open_feature(self, feature: str, base: str, /) -> str: ...

    def submit(self, feature: str, task: str, head: str, started_from: str, ref: str, /) -> None: ...

    def step(self) -> int: ...

    def expose(self, feature: str, /) -> None: ...

    def events(self, feature: str, after: int = 0, /) -> Sequence[Event]: ...

    def status(self, feature: str, open_tasks: Sequence[str] = (), /) -> Status: ...

    def pause(self, feature: str, /) -> None: ...

    def revert(self, feature: str, task: str, dependents: Sequence[str] = (), /) -> int: ...


@dataclass(frozen=True, slots=True)
class Evidence:
    point: str
    kind: str
    status: EvidenceStatus
    tree: str = ""
    summary: str = ""
    ref: str = ""


@dataclass(frozen=True, slots=True)
class Artifact:
    point: str
    path: str
    file: Path
    mime: str
    role: str
    case: str = ""
    viewport: str = ""
    label: str = ""
    text: str = ""


class Prover(Protocol):
    def artifacts(self, feature: str, /) -> Sequence[Artifact]: ...

    def capture(self, feature: str, tip: str, points: Sequence[Point], /) -> Sequence[Evidence]: ...

    def current(self, feature: str, tip: str, points: Sequence[Point], /) -> Sequence[Evidence]: ...


class Pager(Protocol):
    def built(self, feature: str, tip: str, /) -> bool: ...

    def build(self, feature: str, tip: str, /) -> None: ...
