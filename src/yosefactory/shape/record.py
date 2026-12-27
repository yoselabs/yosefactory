"""The shaped record (`yose.shaped/1`) and its strict loader: anything unknown, missing or mistyped is a :class:`RecordError`."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = [
    "Acceptance",
    "Decision",
    "Intent",
    "Node",
    "Option",
    "Proof",
    "Record",
    "RecordError",
    "Repair",
    "Source",
    "Ticket",
    "load",
    "parse",
    "unique",
]

SCHEMA = "yose.shaped/1"
INTENT_KINDS = ("build", "decide", "explain", "musing", "status")
DECISION_KINDS = ("default", "ask")
CLASSES = ("none", "money", "outside", "authority", "irreversible", "data-shape", "contract", "time", "target")
UNDO = ("low", "medium", "high")
TICKET_TYPES = ("feature", "bug", "refactor", "research", "chore")
SIZES = ("s", "m")
PROOF_KINDS = ("new-test", "existing-check", "command", "owner-look")


class RecordError(Exception):
    """The record is not a `yose.shaped/1` document; the message names the path."""


@dataclass(frozen=True, slots=True)
class Source:
    file: str
    sha256: str


@dataclass(frozen=True, slots=True)
class Repair:
    heard: str
    meant: str
    basis: str


@dataclass(frozen=True, slots=True)
class Intent:
    id: str
    kind: str
    quote: str
    says: str
    note: str = ""
    answer: str = ""


@dataclass(frozen=True, slots=True)
class Option:
    id: str
    label: str


@dataclass(frozen=True, slots=True)
class Decision:
    """``class_`` is the record's ``class`` key, which Python reserves. ``cost``: what a wrong choice loses once the work landed."""

    id: str
    kind: str
    class_: str
    undo: str
    intents: tuple[str, ...]
    says: str
    options: tuple[Option, ...]
    chose: str
    why: str
    heard: str = ""
    cost: str = ""


@dataclass(frozen=True, slots=True)
class Proof:
    kind: str
    ref: str
    observes: str = ""


@dataclass(frozen=True, slots=True)
class Acceptance:
    id: str
    then: str
    proof: Proof
    given: str = ""
    when: str = ""
    keeps: bool = False


@dataclass(frozen=True, slots=True)
class Ticket:
    key: str
    title: str
    type: str
    size: str
    intents: tuple[str, ...]
    outcome: str
    acceptance: tuple[Acceptance, ...]
    area: str = ""
    names: tuple[str, ...] = ()
    non_goals: tuple[str, ...] = ()
    rests_on: tuple[str, ...] = ()
    gated_by: tuple[str, ...] = ()
    start_after: tuple[str, ...] = ()
    repo: str = ""


@dataclass(frozen=True, slots=True)
class Record:
    schema: str
    intake: str
    repo: str
    source: Source
    intents: tuple[Intent, ...]
    repairs: tuple[Repair, ...] = ()
    decisions: tuple[Decision, ...] = ()
    tickets: tuple[Ticket, ...] = ()
    context: str = ""
    unchecked: tuple[str, ...] = ()


def _fail(path: str, why: str) -> RecordError:
    return RecordError(f"{path}: {why}")


class Node:
    """One JSON object being read: every key must be taken before :meth:`done`."""

    def __init__(self, raw: object, path: str, document: str = "record") -> None:
        if not isinstance(raw, dict):
            raise _fail(path or document, "must be an object")
        self._raw = cast("dict[str, object]", raw)
        self._path = path
        self._taken: set[str] = set()

    def _at(self, key: str) -> str:
        return f"{self._path}.{key}" if self._path else key

    def _take(self, key: str, *, required: bool) -> object | None:
        self._taken.add(key)
        if key not in self._raw:
            if required:
                raise _fail(self._at(key), "missing")
            return None
        return self._raw[key]

    def text(self, key: str, default: str | None = None, *, enum: tuple[str, ...] = ()) -> str:
        value = self._take(key, required=default is None)
        if default is not None and key not in self._raw:
            return default
        if not isinstance(value, str):
            raise _fail(self._at(key), "must be a string")
        if enum and value not in enum:
            raise _fail(self._at(key), f"must be one of {', '.join(enum)}; got {value!r}")
        return value

    def flag(self, key: str) -> bool:
        value = self._take(key, required=False)
        if key not in self._raw:
            return False
        if not isinstance(value, bool):
            raise _fail(self._at(key), "must be true or false")
        return value

    def _items(self, key: str, *, required: bool) -> list[object]:
        value = self._take(key, required=required)
        if key not in self._raw:
            return []
        if not isinstance(value, list):
            raise _fail(self._at(key), "must be a list")
        return cast("list[object]", value)

    def texts(self, key: str, *, required: bool = False) -> tuple[str, ...]:
        out: list[str] = []
        for i, item in enumerate(self._items(key, required=required)):
            if not isinstance(item, str):
                where = f"{self._at(key)}[{i}]"
                raise _fail(where, "must be a string")
            out.append(item)
        return tuple(out)

    def nodes(self, key: str, *, required: bool = False) -> list[Node]:
        return [Node(item, f"{self._at(key)}[{i}]") for i, item in enumerate(self._items(key, required=required))]

    def node(self, key: str) -> Node:
        return Node(self._take(key, required=True), self._at(key))

    def done(self) -> None:
        for key in self._raw:
            if key not in self._taken:
                raise _fail(self._at(key), "unknown key")


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            message = f"duplicate key {key!r}"
            raise RecordError(message)
        out[key] = value
    return out


def unique(path: str, field: str, ids: Iterable[str]) -> None:
    seen: set[str] = set()
    for i, one in enumerate(ids):
        if one in seen:
            where = f"{path}[{i}].{field}"
            raise _fail(where, f"duplicate id {one!r}")
        seen.add(one)


def _repair(n: Node) -> Repair:
    out = Repair(n.text("heard"), n.text("meant"), n.text("basis"))
    n.done()
    return out


def _intent(n: Node) -> Intent:
    out = Intent(n.text("id"), n.text("kind", enum=INTENT_KINDS), n.text("quote"), n.text("says"), n.text("note", ""), n.text("answer", ""))
    n.done()
    return out


def _option(n: Node) -> Option:
    out = Option(n.text("id"), n.text("label"))
    n.done()
    return out


def _decision(n: Node) -> Decision:
    out = Decision(
        id=n.text("id"),
        kind=n.text("kind", enum=DECISION_KINDS),
        class_=n.text("class", enum=CLASSES),
        undo=n.text("undo", enum=UNDO),
        intents=n.texts("intents", required=True),
        says=n.text("says"),
        options=tuple(_option(o) for o in n.nodes("options", required=True)),
        chose=n.text("chose"),
        why=n.text("why"),
        heard=n.text("heard", ""),
        cost=n.text("cost", ""),
    )
    n.done()
    return out


def _acceptance(n: Node) -> Acceptance:
    p = n.node("proof")
    proof = Proof(p.text("kind", enum=PROOF_KINDS), p.text("ref"), p.text("observes", ""))
    p.done()
    out = Acceptance(n.text("id"), n.text("then"), proof, n.text("given", ""), n.text("when", ""), n.flag("keeps"))
    n.done()
    return out


def _ticket(n: Node) -> Ticket:
    out = Ticket(
        key=n.text("key"),
        title=n.text("title"),
        type=n.text("type", enum=TICKET_TYPES),
        size=n.text("size", enum=SIZES),
        intents=n.texts("intents", required=True),
        outcome=n.text("outcome"),
        acceptance=tuple(_acceptance(a) for a in n.nodes("acceptance", required=True)),
        area=n.text("area", ""),
        names=n.texts("names"),
        non_goals=n.texts("non_goals"),
        rests_on=n.texts("rests_on"),
        gated_by=n.texts("gated_by"),
        start_after=n.texts("start_after"),
        repo=n.text("repo", ""),
    )
    n.done()
    return out


def parse(text: str, document: str = "record") -> Node:
    """The root object of a JSON document; a duplicate key is refused."""
    try:
        raw: object = json.loads(text, object_pairs_hook=_no_duplicates)
    except ValueError as exc:
        message = f"not JSON ({exc})"
        raise RecordError(message) from exc
    return Node(raw, "", document)


def load(text: str) -> Record:
    """Parse one record; a duplicate key, an unknown key, a missing field, a wrong type or a wrong enum value is refused."""
    n = parse(text)
    s = n.node("source")
    source = Source(s.text("file"), s.text("sha256"))
    s.done()
    record = Record(
        schema=n.text("schema", enum=(SCHEMA,)),
        intake=n.text("intake"),
        repo=n.text("repo"),
        source=source,
        intents=tuple(_intent(i) for i in n.nodes("intents", required=True)),
        repairs=tuple(_repair(r) for r in n.nodes("repairs")),
        decisions=tuple(_decision(d) for d in n.nodes("decisions")),
        tickets=tuple(_ticket(t) for t in n.nodes("tickets")),
        context=n.text("context", ""),
        unchecked=n.texts("unchecked"),
    )
    n.done()
    unique("intents", "id", (i.id for i in record.intents))
    unique("decisions", "id", (d.id for d in record.decisions))
    unique("tickets", "key", (t.key for t in record.tickets))
    return record
