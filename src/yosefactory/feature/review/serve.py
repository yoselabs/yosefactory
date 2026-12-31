from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.feature import intents
from yosefactory.feature.controller import observe
from yosefactory.feature.derive import derive
from yosefactory.feature.jsonx import text
from yosefactory.feature.record import Record
from yosefactory.feature.review.view import Extra, feature_view, merges_from_git
from yosefactory.feature.reviewing import review_of

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from yosefactory.feature.controller import World
    from yosefactory.feature.jsonx import Obj

SAFE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp", "video/webm", "video/mp4", "text/plain"})

__all__ = ["SAFE_TYPES", "FeatureSource"]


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
        world = self.world_for(record)
        inputs = observe(world)
        view = derive(inputs)
        base = inputs.feature.base
        merges = merges_from_git(self.repo, base, view.tip) if view.tip and base else []
        return feature_view(inputs, view, base, Extra(merges, dict(review_of(record)), world.prover.artifacts(feature)))

    def evidence_file(self, feature: str, tip: str, path: str, /) -> tuple[bytes, str] | None:
        if feature not in self._ids():
            return None
        record = Record(self.root, self.repo.name, feature)
        world = self.world_for(record)
        status = world.integrator.status(feature, ())
        if status is None or status.tip != tip:
            return None
        for ref in world.prover.artifacts(feature):
            if ref.path == path:
                return ref.file.read_bytes(), ref.mime if ref.mime in SAFE_TYPES else "application/octet-stream"
        return None

    def listing(self) -> list[Obj]:
        rows = [self.one(i) for i in self._ids()]
        return [r for r in rows if r is not None]

    def submit(self, body: Obj, /) -> Obj:
        feature = text(body, "feature")
        if feature not in self._ids():
            message = f"no such feature {feature}"
            raise intents.IntentError(message)
        record = Record(self.root, self.repo.name, feature)
        if text(body, "kind") in intents.TIPPED:
            status = self.world_for(record).integrator.status(feature, ())
            shown = text(body, "tip")
            if shown and (status is None or status.tip != shown):
                message = "this feature changed since you opened it; reload and look again"
                raise intents.StaleTipError(message)
        return intents.submit(record, body)
