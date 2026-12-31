from __future__ import annotations

import json
from dataclasses import asdict
from typing import TYPE_CHECKING

from yosefactory.feature.jsonx import JsonError, flag, items, parse_object, strs, text
from yosefactory.feature.model import PROOF_KINDS, Decision, Intent, Point, Spec

if TYPE_CHECKING:
    from collections.abc import Sequence

    from yosefactory.feature.jsonx import Obj

__all__ = ["SpecError", "dump", "gate", "load", "parse", "unanswered"]

_COSTS = ("cheap", "costly")
_MODES = ("asked", "defaulted")


class SpecError(ValueError):
    pass


def _enum[T: str](item: Obj, key: str, allowed: Sequence[T]) -> T:
    value = text(item, key)
    for choice in allowed:
        if choice == value:
            return choice
    message = f"{key} {value!r} is not one of {', '.join(allowed)}"
    raise SpecError(message)


def parse(raw: Obj, revision: int = 1) -> Spec:
    try:
        intents = tuple(Intent(text(i, "id"), text(i, "quote")) for i in items(raw.get("intents", []), "intents"))
        decisions = tuple(
            Decision(
                text(d, "id"),
                text(d, "text"),
                _enum(d, "cost", _COSTS),
                _enum(d, "mode", _MODES),
                text(d, "value"),
                text(d, "default"),
            )
            for d in items(raw.get("decisions", []), "decisions")
        )
        points = tuple(
            Point(text(p, "id"), text(p, "text"), _enum(p, "proof", PROOF_KINDS), strs(p, "command"), flag(p, "before"))
            for p in items(raw.get("points", []), "points")
        )
        return Spec(revision, text(raw, "title"), intents, decisions, points, strs(raw, "non_goals"))
    except JsonError as exc:
        raise SpecError(str(exc)) from exc


def dump(spec: Spec) -> str:
    return json.dumps(asdict(spec), indent=2, sort_keys=True) + "\n"


def load(raw: str) -> Spec:
    try:
        data = parse_object(raw)
        return parse(data, _revision(data))
    except JsonError as exc:
        raise SpecError(str(exc)) from exc


def _revision(data: Obj) -> int:
    value = data.get("revision", 1)
    return value if isinstance(value, int) and not isinstance(value, bool) else 1


def _fold(text: str) -> str:
    return " ".join(text.split())


def gate(spec: Spec, sources: Sequence[str]) -> list[str]:
    problems: list[str] = []
    folded = _fold("\n".join(sources))
    if not spec.title.strip():
        problems.append("title is empty")
    if not spec.intents:
        problems.append("no intent")
    for intent in spec.intents:
        quote = _fold(intent.quote)
        if not quote or quote not in folded:
            problems.append(f"{intent.id}: quote is not in the stored words")
    if not spec.points:
        problems.append("no acceptance point")
    ids = [p.id for p in spec.points]
    problems += [f"{i}: acceptance id used twice" for i in dict.fromkeys(ids) if ids.count(i) > 1]
    for point in spec.points:
        if not point.text.strip():
            problems.append(f"{point.id}: has no text")
        if point.proof in {"test", "command"} and not point.command:
            problems.append(f"{point.id}: proof {point.proof} names no command")
    problems += [f"{d.id}: a costly decision may not be defaulted" for d in spec.decisions if d.cost == "costly" and d.mode == "defaulted"]
    return problems


def unanswered(spec: Spec) -> list[str]:
    return [f"{d.id}: asked and not answered" for d in spec.decisions if d.mode == "asked" and not d.value.strip()]
