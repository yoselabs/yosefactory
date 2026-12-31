from __future__ import annotations

import json
from typing import TYPE_CHECKING, Protocol

from yosefactory.feature.record import write_atomic

if TYPE_CHECKING:
    from yosefactory.feature.ports import Ask
    from yosefactory.feature.record import Record

__all__ = ["CapReachedError", "Capped", "Meter", "spent"]


class CapReachedError(Exception):
    pass


class Meter(Protocol):
    spent_usd: float


def _own(record: Record) -> float:
    path = record.dir / "spend.json"
    return float(json.loads(path.read_text(encoding="utf-8")).get("usd", 0.0)) if path.is_file() else 0.0


def spent(record: Record) -> float:
    return _own(record) + _reviews(record)


def _reviews(record: Record) -> float:
    total = 0.0
    folder = record.dir / "reviews"
    for path in folder.glob("*.json") if folder.is_dir() else ():
        try:
            usd = json.loads(path.read_text(encoding="utf-8")).get("usd", 0.0)
        except ValueError:
            continue
        total += float(usd) if isinstance(usd, (int, float)) and not isinstance(usd, bool) else 0.0
    return total


class Capped:
    def __init__(self, inner: Ask, meter: Meter, record: Record, cap_usd: float) -> None:
        self.inner = inner
        self.meter = meter
        self.record = record
        self.cap_usd = cap_usd

    def __call__(self, role: str, prompt: str, /) -> str:
        before = spent(self.record)
        if before >= self.cap_usd:
            message = f"the feature has spent {before:.2f} USD of its {self.cap_usd:.2f} USD cap; raise the cap to go on"
            raise CapReachedError(message)
        start = self.meter.spent_usd
        try:
            return self.inner(role, prompt)
        finally:
            write_atomic(self.record.dir / "spend.json", json.dumps({"usd": _own(self.record) + self.meter.spent_usd - start}))
