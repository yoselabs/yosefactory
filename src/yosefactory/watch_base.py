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


class PlanView(Protocol):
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


class RoutesView(Protocol):
    @property
    def licenses(self) -> tuple[_License, ...]: ...

    @property
    def retry_unknown_s(self) -> int: ...


@dataclass(frozen=True, slots=True)
class Limits:
    repeat: int = 5
    fail_streak: int = 6
    tool_hung_s: float = 900
    node_share: float = 0.8
    unplanned_failures: int = 3
    node_grace_s: float = 600
    abandoned_s: float = 6 * 3600
    incident_gap_s: float = 60
    recent_s: float = 24 * 3600
    budget_share: float = 0.8
    usual_cost: float = 2.0
    usual_time: float = 2.5
    usual_tokens: float = 2.0
    context_share: float = 0.85
    compactions: int = 2
    trouble_count: int = 3
    trouble_window_s: float = 600
    dead_quiet_s: float = 30
    history_min: int = 3
    max_agent_launches: int = 8


@dataclass(frozen=True, slots=True)
class NodeLimit:
    timeout_s: float
    max_tries: int = 1


@dataclass(frozen=True, slots=True)
class Baseline:
    n: int
    cost_usd: float | None = None
    seconds: float | None = None
    output_tokens: float | None = None


@dataclass(frozen=True, slots=True)
class RunWarning:
    id: str
    code: str
    level: str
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
            "id": self.id,
            "code": self.code,
            "level": self.level,
            "run": self.run,
            "node": self.node,
            "at": self.at,
            "title": self.title,
            "detail": self.detail,
            "observed": self.observed,
            "expected": self.expected,
            "unit": self.unit,
        }


def _num(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _short(text: object, n: int = 70) -> str:
    one = " ".join(str(text).split())
    return one if len(one) <= n else one[: n - 1] + "…"


_SECONDS_AS_MINUTES = 120
_SECONDS_AS_HOURS = 7200


def _dur(seconds: float) -> str:
    s = int(seconds)
    if s < _SECONDS_AS_MINUTES:
        return f"{s} s"
    if s < _SECONDS_AS_HOURS:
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
    out: list[list[Row]] = []
    for e in ev:
        if _is(e, "run", "start") or not out:
            out.append([])
        out[-1].append(e)
    return [s for s in out if any(_is(e, "run", "start") for e in s)] or out


def _seconds(segments: Sequence[Sequence[Row]], until: float) -> float | None:
    total, known = 0.0, False
    for seg in segments:
        begun = next((e for e in seg if _is(e, "run", "start")), None)
        if begun is None:
            continue
        end = next((e for e in reversed(seg) if _is(e, "run", "end")), None)
        total += max((_at(end) if end else until) - _at(begun), 0.0)
        known = True
    return total if known else None
