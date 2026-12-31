from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

from yosefactory.feature.jsonx import JsonError, items, text

if TYPE_CHECKING:
    from yosefactory.feature.jsonx import Obj
    from yosefactory.feature.model import Spec
    from yosefactory.feature.record import Record

__all__ = ["KINDS", "TIPPED", "IntentError", "StaleTipError", "comments_of", "submit", "unshown_of"]

KINDS = ("approve", "send_back", "waive", "look", "comment", "answer")
_COMMENT_TYPES = ("fix", "change")
TIPPED = ("approve", "waive", "look")
_MAX_TEXT = 4000


class IntentError(ValueError):
    status = 400

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        if status is not None:
            self.status = status


class StaleTipError(IntentError):
    status = 409


def _need(body: Obj, key: str) -> str:
    value = text(body, key).strip()
    if not value or len(value) > _MAX_TEXT:
        message = f"{key} is required and at most {_MAX_TEXT} characters"
        raise IntentError(message)
    return value


def _point(spec: Spec | None, body: Obj) -> str:
    point = _need(body, "point")
    if spec is None or point not in {p.id for p in spec.points}:
        message = f"unknown point {point}"
        raise IntentError(message)
    return point


_MAX_UNSHOWN = 50
_MAX_PART = 300


def unshown_of(body: Obj) -> list[str]:
    raw = body.get("unshown", [])
    if not isinstance(raw, list) or len(raw) > _MAX_UNSHOWN:
        message = f"unshown is a list of at most {_MAX_UNSHOWN} parts"
        raise IntentError(message)
    parts: list[object] = raw
    out: list[str] = []
    for part in parts:
        clean = " ".join("".join(c for c in str(part) if c.isprintable() or c.isspace()).split())
        if not isinstance(part, str) or not clean or len(clean) > _MAX_PART:
            message = f"each unshown part is text of at most {_MAX_PART} characters"
            raise IntentError(message)
        out.append(clean)
    return out


def comments_of(body: Obj) -> list[Obj]:
    if "comments" in body:
        return items(body.get("comments"), "comments")
    return [{"type": text(body, "type"), "text": text(body, "text"), "layer": text(body, "layer"), "ref": text(body, "group")}]


def _check(record: Record, body: Obj, kind: str) -> None:
    spec = record.spec()
    if kind in TIPPED:
        _need(body, "tip")
    if kind == "waive":
        _point(spec, body)
        _need(body, "text")
    elif kind == "look":
        point = _point(spec, body)
        if next(p.proof for p in (spec.points if spec else ()) if p.id == point) != "look":
            message = f"{point}: only a point whose proof is a look can be looked at"
            raise IntentError(message)
        _need(body, "text")
    elif kind == "send_back":
        try:
            comments = comments_of(body)
        except JsonError as exc:
            raise IntentError(str(exc)) from exc
        if not comments or any(text(c, "type") not in _COMMENT_TYPES or not text(c, "text").strip() for c in comments):
            message = "send_back needs a comment typed fix or change, with text"
            raise IntentError(message)
    elif kind == "comment":
        _need(body, "text")
    elif kind == "answer":
        _need(body, "question")
        _need(body, "value")


def submit(record: Record, body: Obj, now: float | None = None) -> Obj:
    kind = text(body, "kind")
    if kind not in KINDS:
        message = f"kind is one of {', '.join(KINDS)}"
        raise IntentError(message)
    try:
        _check(record, body, kind)
        if kind == "approve":
            unshown_of(body)
    except JsonError as exc:
        raise IntentError(str(exc)) from exc
    row: Obj = {**body, "feature": record.feature, "at": time.time() if now is None else now}
    record.dir.mkdir(parents=True, exist_ok=True)
    path = record.dir / "intents.jsonl"
    lead = "\n" if path.is_file() and path.stat().st_size and not path.read_bytes().endswith(b"\n") else ""
    with path.open("a", encoding="utf-8") as stream:
        stream.write(lead + json.dumps(row, sort_keys=True) + "\n")
    return {"state": "pending", "kind": kind}
