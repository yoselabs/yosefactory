"""The loader takes a `yose.shaped/1` record and nothing else."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from yosefactory.shape import RecordError, load

if TYPE_CHECKING:
    from collections.abc import Callable

type Shaped = Callable[[dict[str, object]], str]


def test_the_golden_record_loads(shaped: Shaped) -> None:
    record = load(shaped({}))
    assert record.schema == "yose.shaped/1"
    assert [i.id for i in record.intents] == ["I1", "I2"]
    assert record.repairs[0].meant == "Codex"
    decision = record.decisions[0]
    assert (decision.class_, decision.undo, decision.chose) == ("none", "low", "read-gate-summary")
    assert decision.cost == ""
    assert load(shaped({"decisions.0.cost": "One field is renamed."})).decisions[0].cost == "One field is renamed."
    ticket = record.tickets[0]
    assert ticket.names == ("GateResult.steps",)
    assert ticket.rests_on == ("D1",)
    assert ticket.acceptance[0].proof.observes == "two step rows, one FAIL"
    assert not ticket.acceptance[0].keeps


def test_optional_fields_take_their_defaults(shaped: Shaped) -> None:
    ticket_keys = ("area", "names", "non_goals", "rests_on", "gated_by", "start_after", "acceptance.0.given", "acceptance.0.when")
    drop: dict[str, object] = {f"tickets.0.{key}": ... for key in ticket_keys}
    drop |= {"repairs": ..., "decisions": ..., "intents.1.note": ..., "tickets.0.acceptance.0.proof.observes": ...}
    record = load(shaped(drop))
    ticket = record.tickets[0]
    assert (record.repairs, record.decisions, record.intents[1].note) == ((), (), "")
    assert (ticket.area, ticket.names, ticket.non_goals, ticket.rests_on, ticket.gated_by, ticket.start_after) == ("", (), (), (), (), ())
    item = ticket.acceptance[0]
    assert (item.given, item.when, item.keeps, item.proof.observes) == ("", "", False, "")
    assert load(shaped({"tickets": ..., "decisions.0.heard": ...})).tickets == ()


def test_a_duplicate_key_is_refused(shaped: Shaped) -> None:
    text = shaped({}).replace('"repo":', '"intake": "again", "repo":', 1)
    with pytest.raises(RecordError, match="duplicate key 'intake'"):
        load(text)


@pytest.mark.parametrize(
    ("edits", "message"),
    [
        ({"extra": 1}, r"^extra: unknown key"),
        ({"source.path": "x"}, r"^source\.path: unknown key"),
        ({"tickets.0.acceptance.0.proof.files": []}, r"^tickets\[0\]\.acceptance\[0\]\.proof\.files: unknown key"),
        ({"tickets.0.acceptance.0.proof.kind": "vibes"}, r"^tickets\[0\]\.acceptance\[0\]\.proof\.kind: must be one of new-test"),
        ({"schema": "yose.shaped/2"}, r"^schema: must be one of"),
        ({"intents.1.kind": "wish"}, r"^intents\[1\]\.kind: must be one of"),
        ({"decisions.0.class": "risky"}, r"^decisions\[0\]\.class: must be one of"),
        ({"decisions.0.kind": "maybe"}, r"^decisions\[0\]\.kind: must be one of"),
        ({"decisions.0.undo": "never"}, r"^decisions\[0\]\.undo: must be one of"),
        ({"tickets.0.type": "epic"}, r"^tickets\[0\]\.type: must be one of"),
        ({"tickets.0.size": "xl"}, r"^tickets\[0\]\.size: must be one of"),
        ({"intents": ...}, r"^intents: missing"),
        ({"source.sha256": ...}, r"^source\.sha256: missing"),
        ({"tickets.0.acceptance.0.then": ...}, r"^tickets\[0\]\.acceptance\[0\]\.then: missing"),
        ({"decisions.0.options.1.label": ...}, r"^decisions\[0\]\.options\[1\]\.label: missing"),
        ({"repo": 7}, r"^repo: must be a string"),
        ({"intents.0.note": None}, r"^intents\[0\]\.note: must be a string"),
        ({"decisions.0.cost": 3}, r"^decisions\[0\]\.cost: must be a string"),
        ({"tickets.0.names": "GateResult.steps"}, r"^tickets\[0\]\.names: must be a list"),
        ({"tickets.0.names": [1]}, r"^tickets\[0\]\.names\[0\]: must be a string"),
        ({"tickets.0.acceptance.0.keeps": "yes"}, r"^tickets\[0\]\.acceptance\[0\]\.keeps: must be true or false"),
        ({"tickets.0.acceptance.0": "A1"}, r"^tickets\[0\]\.acceptance\[0\]: must be an object"),
        ({"source": []}, r"^source: must be an object"),
        ({"intents.1.id": "I1"}, r"^intents\[1\]\.id: duplicate id 'I1'"),
    ],
)
def test_a_malformed_record_is_refused_with_its_path(shaped: Shaped, edits: dict[str, object], message: str) -> None:
    with pytest.raises(RecordError, match=message):
        load(shaped(edits))


def test_duplicate_decision_and_ticket_ids_are_refused(shaped: Shaped) -> None:
    record = load(shaped({}))
    assert record.tickets
    two = '"tickets": [{"key": "T1", "title": "a", "type": "chore", "size": "s", "intents": [], "outcome": "", "acceptance": []},'
    with pytest.raises(RecordError, match=r"^tickets\[1\]\.key: duplicate id 'T1'"):
        load(shaped({}).replace('"tickets": [', two, 1))
    again = '"decisions": [{"id": "D1", "kind": "ask", "class": "none", "undo": "low", "intents": [], "says": "", "options": [],'
    with pytest.raises(RecordError, match=r"^decisions\[1\]\.id: duplicate id 'D1'"):
        load(shaped({}).replace('"decisions": [', again + ' "chose": "", "why": ""},', 1))


def test_what_is_not_a_json_object_is_refused() -> None:
    with pytest.raises(RecordError, match="not JSON"):
        load("{nope")
    with pytest.raises(RecordError, match="must be an object"):
        load("[]")
