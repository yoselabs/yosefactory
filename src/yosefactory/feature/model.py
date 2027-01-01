from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

__all__ = [
    "PROOF_DIR",
    "Decision",
    "Intent",
    "Point",
    "ProofKind",
    "Spec",
    "TaskPlan",
    "TaskState",
]

PROOF_DIR = ".yose/proof"
ProofKind = Literal["test", "command", "screenshot", "look"]
TaskState = Literal["waiting", "ready", "built", "running", "parked", "merged", "deferred"]
PROOF_KINDS: tuple[ProofKind, ...] = ("test", "command", "screenshot", "look")
SIZES = ("s", "m", "l")


@dataclass(frozen=True, slots=True)
class Intent:
    id: str
    quote: str


@dataclass(frozen=True, slots=True)
class Decision:
    id: str
    text: str
    cost: Literal["cheap", "costly"]
    mode: Literal["asked", "defaulted"]
    value: str = ""
    default: str = ""


@dataclass(frozen=True, slots=True)
class Point:
    id: str
    text: str
    proof: ProofKind
    command: tuple[str, ...] = ()
    before: bool = False
    plain: str = ""
    decisions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Spec:
    revision: int
    title: str
    intents: tuple[Intent, ...]
    decisions: tuple[Decision, ...]
    points: tuple[Point, ...]
    non_goals: tuple[str, ...] = ()
    version: int = 1


@dataclass(frozen=True, slots=True)
class TaskPlan:
    key: str
    title: str
    size: Literal["s", "m", "l"]
    serves: tuple[str, ...]
    touches: tuple[str, ...]
    needs: tuple[str, ...]
    brief: str
