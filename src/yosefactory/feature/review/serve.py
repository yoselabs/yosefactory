from __future__ import annotations

import re
import secrets
import shutil
import threading
import time
from dataclasses import replace
from typing import TYPE_CHECKING

from yosefactory.feature import intents, receipts
from yosefactory.feature.basis import BaseUnreadableError, fetch_base, real_base
from yosefactory.feature.controller import observe
from yosefactory.feature.derive import derive
from yosefactory.feature.jsonx import JsonError, items, text
from yosefactory.feature.record import Record
from yosefactory.feature.review.view import Extra, feature_view, lowered_from_git, merges_from_git
from yosefactory.feature.reviewer import review_view
from yosefactory.feature.reviewing import outcomes_of, review_of

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from yosefactory.feature.controller import World
    from yosefactory.feature.jsonx import Obj

SAFE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp", "video/webm", "video/mp4", "text/plain"})

MAX_UNSHAPED = 3
_ID_TRIES = 20
_FETCH_EVERY_S = 60.0
_ID = re.compile(r"F-[0-9]{8}-[0-9a-f]{4}")
_CREATE = threading.Lock()
_TITLE_MAX = 80

__all__ = ["MAX_UNSHAPED", "SAFE_TYPES", "FeatureSource"]


def _objects(value: object) -> list[Obj]:
    try:
        return items(value)
    except JsonError:
        return []


def _since(folder: Path) -> float:
    try:
        return max((p.stat().st_mtime for p in folder.iterdir() if p.is_file()), default=0.0)
    except OSError:
        return 0.0


class FeatureSource:
    def __init__(
        self, root: Path, repo: Path, world_for: Callable[[Record], World], token: Callable[[int], str] = secrets.token_hex
    ) -> None:
        self.token = token
        self.root = root
        self.repo = repo
        self.world_for = world_for

    def ids(self) -> list[str]:
        folder = self.root / "features" / self.repo.name
        return sorted(p.name for p in folder.iterdir() if p.is_dir() and _ID.fullmatch(p.name)) if folder.is_dir() else []

    def _merges(self, base: str, tip: str) -> list[Obj]:
        if not tip or not base:
            return []
        try:
            fetch_base(self.repo, base, every=_FETCH_EVERY_S)
        except BaseUnreadableError:
            pass
        try:
            return merges_from_git(self.repo, real_base(self.repo, base, tip, fetch=False), tip)
        except BaseUnreadableError:
            return []

    def one(self, feature: str, /) -> Obj | None:
        if feature not in self.ids():
            return None
        record = Record(self.root, self.repo.name, feature)
        world = self.world_for(record)
        inputs = observe(world)
        view = derive(inputs)
        base = inputs.feature.base
        merges = self._merges(base, view.tip)
        merged = {t.key.rsplit("/", 1)[-1] for t in view.tasks if t.state == "merged"}
        extra = Extra(
            merges,
            dict(review_of(record, merged, view.tip)),
            world.prover.artifacts(feature),
            outcomes_of(record),
            receipts.published(record),
            publishing=world.publisher is not None,
            lowered=lowered_from_git(self.repo, base, view.tip) if view.tip and base else [],
            reviewer=review_view(record, view.tip, enabled=world.reviewer is not None, now=time.time()),
        )
        return feature_view(inputs, view, base, extra)

    def files(self, feature: str, /) -> dict[str, str]:
        if feature not in self.ids():
            return {}
        world = self.world_for(Record(self.root, self.repo.name, feature))
        return {ref.path: str(ref.file) for ref in world.prover.artifacts(feature)}

    def evidence_file(self, feature: str, tip: str, path: str, /) -> tuple[bytes, str] | None:
        if feature not in self.ids():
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
        rows = [self.one(i) for i in self.ids()]
        return [r for r in rows if r is not None]

    def create(self, words: str, title: str, /) -> Obj:
        try:
            words.encode("utf-8")
            title.encode("utf-8")
        except UnicodeEncodeError as exc:
            message = "the text is not valid Unicode"
            raise intents.IntentError(message) from exc
        with _CREATE:
            unshaped = sum(1 for i in self.ids() if Record(self.root, self.repo.name, i).spec() is None)
            if unshaped >= MAX_UNSHAPED:
                message = f"{unshaped} ideas are still waiting to be shaped; shape or drop one first"
                raise intents.IntentError(message, 429)
            record = self._fresh()
            try:
                record.say(words, by="owner")
                shown = title.strip() or " ".join(words.split())[:_TITLE_MAX]
                record.write_feature(replace(record.feature_json(), title=shown))
            except OSError:
                shutil.rmtree(record.dir, ignore_errors=True)
                raise
        return {"feature": record.feature, "state": "pending"}

    def _fresh(self) -> Record:
        stamp = time.strftime("%Y%m%d", time.gmtime())
        for _ in range(_ID_TRIES):
            record = Record(self.root, self.repo.name, f"F-{stamp}-{self.token(2)}")
            try:
                record.dir.mkdir(parents=True, exist_ok=False)
            except FileExistsError:
                continue
            return record
        message = "could not find a free id; try again"
        raise intents.IntentError(message, 503)

    def digest(self) -> tuple[list[Obj], dict[str, str]]:
        rows = self.listing()
        tasks = {text(t, "key"): text(t, "state") for row in rows for t in _objects(row.get("tasks"))}
        return self._waiting(rows), tasks

    def waiting(self) -> list[Obj]:
        return self._waiting(self.listing())

    def _waiting(self, rows: list[Obj]) -> list[Obj]:
        out: list[Obj] = []
        for feature in rows:
            fid = text(feature, "id")
            title = text(feature, "title") or Record(self.root, self.repo.name, fid).feature_json().title or fid
            since = _since(self.root / "features" / self.repo.name / fid)
            if feature.get("state") == "ready_for_review" and not feature.get("approved"):
                out.append({"kind": "feature", "id": fid, "title": title, "since": since, "why": "review"})
            elif feature.get("state") == "stuck":
                out.append({"kind": "feature", "id": fid, "title": title, "since": since, "why": "stuck"})
            questions = feature.get("questions")
            asked = _objects(questions)
            out.extend(
                {
                    "kind": "feature",
                    "id": f"{fid}/{text(q, 'id')}",
                    "title": f"{title}: {text(q, 'text')}",
                    "since": since,
                    "why": "question",
                }
                for q in asked
            )
        return out

    def submit(self, body: Obj, /) -> Obj:
        feature = text(body, "feature")
        if feature not in self.ids():
            message = f"no such feature {feature}"
            raise intents.IntentError(message)
        record = Record(self.root, self.repo.name, feature)
        if text(body, "kind") == "approve":
            shown = self.one(feature)
            state = text(shown, "state") if shown else ""
            if state != "ready_for_review":
                message = f"this feature is not ready for review (it is {state or 'unknown'}), so it cannot be accepted yet"
                raise intents.StaleTipError(message)
        if text(body, "kind") in intents.TIPPED:
            status = self.world_for(record).integrator.status(feature, ())
            shown = text(body, "tip")
            if shown and (status is None or status.tip != shown):
                message = "this feature changed since you opened it; reload and look again"
                raise intents.StaleTipError(message)
        return intents.submit(record, body)
