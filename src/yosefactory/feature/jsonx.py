from __future__ import annotations

import json

__all__ = ["JsonError", "Obj", "flag", "items", "number", "obj", "parse_object", "strs", "text"]

type Obj = dict[str, object]


class JsonError(ValueError):
    pass


def obj(value: object) -> Obj:
    if not isinstance(value, dict):
        message = "expected a JSON object"
        raise JsonError(message)
    entries: dict[object, object] = value
    result: Obj = {}
    for key, member in entries.items():
        if not isinstance(key, str):
            message = "expected string keys"
            raise JsonError(message)
        result[key] = member
    return result


def items(value: object, name: str = "list") -> list[Obj]:
    if not isinstance(value, list):
        message = f"{name} must be a list"
        raise JsonError(message)
    members: list[object] = value
    return [obj(v) for v in members]


def text(source: Obj, key: str, default: str = "") -> str:
    value = source.get(key, default)
    if not isinstance(value, str):
        message = f"{key} must be text"
        raise JsonError(message)
    return value


def number(source: Obj, key: str, default: float = 0.0) -> float:
    value = source.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        message = f"{key} must be a number"
        raise JsonError(message)
    return float(value)


def flag(source: Obj, key: str) -> bool:
    return source.get(key) is True


def strs(source: Obj, key: str) -> tuple[str, ...]:
    value = source.get(key, [])
    if not isinstance(value, list):
        message = f"{key} must be a list"
        raise JsonError(message)
    members: list[object] = value
    return tuple(str(v) for v in members)


def parse_object(raw: str) -> Obj:
    try:
        return obj(json.loads(raw))
    except ValueError as exc:
        message = f"not valid JSON: {exc}"
        raise JsonError(message) from exc
