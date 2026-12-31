from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from yosefactory.watch import baseline, cost_excess

if TYPE_CHECKING:
    from yosefactory.serve.sources import Row
    from yosefactory.watch import Baseline, Limits

__all__ = ["CostFlags"]

_KEPT = ("run", "end")


@dataclass(slots=True)
class CostFlags:
    _lines: dict[str, list[Row]] = field(default_factory=dict)
    _usual: dict[tuple[str, str, Limits, float | None], Baseline] = field(default_factory=dict)

    def keep(self, run: str, line: Row) -> None:
        if line.get("type") in _KEPT:
            self._lines.setdefault(run, []).append(line)
            self._usual.clear()

    def forget(self, run: str) -> None:
        if self._lines.pop(run, None):
            self._usual.clear()

    def usual(self, run: str, workflow: str, limits: Limits, *, until: float | None = None) -> Baseline:
        key = (run, workflow, limits, until)
        if key not in self._usual:
            self._usual[key] = baseline(self._lines, workflow, skip=run, limits=limits, until=until)
        return self._usual[key]

    def flag(self, run: str, limits: Limits, *, until: float | None = None) -> Row | None:
        lines = self._lines.get(run, [])
        began = next((e for e in reversed(lines) if e.get("type") == "run" and e.get("state") == "start"), None)
        workflow = str(began.get("workflow", "")) if began else ""
        if not workflow:
            return None
        found = cost_excess(lines, self.usual(run, workflow, limits, until=until), limits)
        if found is None:
            return None
        return {"spent": round(found.spent, 4), "usual": round(found.usual, 4), "isMinimum": found.at_least}
