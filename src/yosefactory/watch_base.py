# ruff: noqa: PYI046
"""The words the run warnings share: the shapes read, the limits, one warning, and small helpers. See :mod:`yosefactory.watch`."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


type Row = dict[str, object]


class _Retry(Protocol):
    @property
    def stop_if_same(self) -> bool: ...


class _Node(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def kind(self) -> str: ...

    @property
    def timeout_s(self) -> int: ...

    @property
    def argv(self) -> tuple[str, ...]: ...

    @property
    def retry(self) -> _Retry | None: ...


class _Step(Protocol):
    @property
    def node(self) -> _Node: ...

    @property
    def back_to(self) -> str: ...

    @property
    def max_tries(self) -> int: ...


class _Plan(Protocol):
    """What this file reads of an ``any_workflow`` Plan."""

    @property
    def name(self) -> str: ...

    @property
    def steps(self) -> tuple[_Step, ...]: ...


class _License(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def harness(self) -> str: ...

    @property
    def exe(self) -> str: ...


class _Routes(Protocol):
    @property
    def licenses(self) -> tuple[_License, ...]: ...

    @property
    def retry_unknown_s(self) -> int: ...


@dataclass(frozen=True, slots=True)
class Limits:
    """Every number a warning is compared with, in one place. Each is a plain choice, not a measurement; change them freely."""

    repeat: int = 5  # the same command this many times in a row
    fail_streak: int = 6  # this many commands in a row that failed
    tool_hung_s: float = 900  # one command begun and not ended for this long
    node_share: float = 0.8  # an agent attempt that has used this share of its time limit
    unplanned_failures: int = 3  # with no plan to say the limit: a node that has failed this many times
    node_grace_s: float = 600  # past its time limit plus this, an attempt is a dead one, not a slow one
    abandoned_s: float = 6 * 3600  # a run with no line for this long is not live
    incident_gap_s: float = 60  # the same error line within this many seconds is one incident
    recent_s: float = 24 * 3600  # scan_repo skips runs whose newest line is older than this
    budget_share: float = 0.8  # spend at this share of the budget (over 1.0 is "over")
    usual_cost: float = 2.0  # spend at this many times the usual cost of this workflow
    usual_time: float = 2.5  # run time at this many times the usual
    usual_tokens: float = 2.0  # output tokens at this many times the usual
    context_share: float = 0.85  # the context window this full
    compactions: int = 2  # the context squeezed this many times
    trouble_count: int = 3  # harness errors, reconnects or rate limits ...
    trouble_window_s: float = 600  # ... inside this many seconds
    dead_quiet_s: float = 30  # an agent process gone and no event for this long
    history_min: int = 3  # finished runs needed before "usual" means anything
    max_agent_launches: int = 8  # preflight: worst-case agent launches in one run


@dataclass(frozen=True, slots=True)
class NodeLimit:
    timeout_s: float
    max_tries: int = 1


@dataclass(frozen=True, slots=True)
class Baseline:
    """What finished runs of one workflow usually cost: medians, and how many runs each rests on (``None`` = not known)."""

    n: int
    cost_usd: float | None = None
    seconds: float | None = None
    output_tokens: float | None = None


@dataclass(frozen=True, slots=True)
class Warning_:  # noqa: N801  # not ``Warning``: that is the builtin
    id: str
    code: str
    level: str  # notice | warn
    title: str
    detail: str
    run: str = ""
    node: str = ""
    at: float = 0.0
    observed: float | str | None = None
    expected: float | str | None = None
    unit: str = ""

    def to_dict(self) -> Row:
        return {
            "id": self.id, "code": self.code, "level": self.level, "run": self.run, "node": self.node, "at": self.at,
            "title": self.title, "detail": self.detail, "observed": self.observed, "expected": self.expected, "unit": self.unit,
        }  # fmt: skip


def _num(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _short(text: object, n: int = 70) -> str:
    one = " ".join(str(text).split())
    return one if len(one) <= n else one[: n - 1] + "…"


def _dur(seconds: float) -> str:
    s = int(seconds)
    if s < 120:
        return f"{s} s"
    if s < 7200:
        return f"{s // 60} min"
    return f"{s / 3600:.1f} h"


def _usd(x: float) -> str:
    return f"${x:.2f}"


def _at(e: Mapping[str, object]) -> float:
    return _num(e.get("at")) or 0.0


def _node(e: Mapping[str, object]) -> str:
    return str(e.get("node", ""))


def _attempt(e: Mapping[str, object]) -> str:
    return str(e.get("attempt", ""))


def _is(e: Mapping[str, object], type_: str, state: str = "") -> bool:
    return e.get("type") == type_ and (not state or e.get("state") == state)


def _segments(ev: Sequence[Row]) -> list[list[Row]]:
    """The lines of each ``yose run`` of this run id: a resume starts a new segment at its ``run start`` line."""
    out: list[list[Row]] = []
    for e in ev:
        if _is(e, "run", "start") or not out:
            out.append([])
        out[-1].append(e)
    return [s for s in out if any(_is(e, "run", "start") for e in s)] or out


def _seconds(segments: Sequence[Sequence[Row]], until: float) -> float | None:
    """Time the run was actually running: each segment from its start to its end (the last one to ``until`` if it has none)."""
    total, known = 0.0, False
    for seg in segments:
        begun = next((e for e in seg if _is(e, "run", "start")), None)
        if begun is None:
            continue
        end = next((e for e in reversed(seg) if _is(e, "run", "end")), None)
        total += max((_at(end) if end else until) - _at(begun), 0.0)
        known = True
    return total if known else None
