from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.feature import intents
from yosefactory.feature.controller import observe
from yosefactory.feature.derive import derive
from yosefactory.feature.jsonx import text
from yosefactory.feature.record import Record
from yosefactory.feature.view import feature_view, merges_from_git

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from yosefactory.feature.controller import World
    from yosefactory.feature.jsonx import Obj

__all__ = ["FeatureSource"]


class FeatureSource:
    def __init__(self, root: Path, repo: Path, world_for: Callable[[Record], World]) -> None:
        self.root = root
        self.repo = repo
        self.world_for = world_for

    def _ids(self) -> list[str]:
        folder = self.root / "features" / self.repo.name
        return sorted(p.name for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []

    def one(self, feature: str, /) -> Obj | None:
        if feature not in self._ids():
            return None
        record = Record(self.root, self.repo.name, feature)
        inputs = observe(self.world_for(record))
        view = derive(inputs)
        base = inputs.feature.base
        merges = merges_from_git(self.repo, base, view.tip) if view.tip and base else []
        return feature_view(inputs, view, base, merges)

    def listing(self) -> list[Obj]:
        rows = [self.one(i) for i in self._ids()]
        return [{"id": r["id"], "title": r["title"], "state": r["state"], "counts": r["counts"]} for r in rows if r is not None]

    def submit(self, body: Obj, /) -> Obj:
        feature = text(body, "feature")
        if feature not in self._ids():
            message = f"no such feature {feature}"
            raise intents.IntentError(message)
        return intents.submit(Record(self.root, self.repo.name, feature), body)
