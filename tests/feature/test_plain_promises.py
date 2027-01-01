from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

from tests.feature.test_e2e import SPEC, WORDS
from yosefactory.feature import spec as specs
from yosefactory.feature.record import Record
from yosefactory.feature.shaping import steps

if TYPE_CHECKING:
    from pathlib import Path

FEATURE = "F-20261231-0003"
POINTS: list[dict[str, object]] = json.loads(json.dumps(SPEC))["points"]


class Script:
    def __init__(self, answers: dict[str, list[object]]) -> None:
        self.answers = {k: list(v) for k, v in answers.items()}
        self.calls: list[tuple[str, str]] = []

    def __call__(self, role: str, prompt: str, /) -> str:
        self.calls.append((role, prompt))
        return json.dumps(self.answers[role].pop(0))


def _with(plain: str, decisions: list[str] | None = None) -> dict[str, object]:
    point = {**POINTS[0], "plain": plain, "decisions": decisions or []}
    return {**SPEC, "points": [point]}


def _record(tmp_path: Path) -> Record:
    record = Record(tmp_path, "r", FEATURE)
    record.say(WORDS, by="coordinator")
    return record


def test_a_new_spec_is_refused_without_a_plain_sentence_and_the_model_is_sent_back(tmp_path: Path) -> None:
    ask = Script({"shape": [_with(""), _with("A costly run has a badge")]})
    spec, problems = steps.propose_spec(ask, _record(tmp_path))
    assert problems == []
    assert spec.version == specs.PLAIN_VERSION
    assert "A1: has no plain sentence for the owner" in ask.calls[1][1]


def test_a_plain_sentence_may_not_carry_code_names_or_decision_numbers() -> None:
    for bad in ("Decision D3 is honoured", "It uses isMinimum", "The max_cost setting applies", "Shows `badge`"):
        spec = specs.parse(_with(bad))
        problems = specs.gate(replace_version(spec), [WORDS])
        assert any("plain sentence uses a code name" in p for p in problems), bad


def test_a_point_may_only_refer_to_decisions_the_spec_has() -> None:
    spec = replace_version(specs.parse(_with("A costly run has a badge", ["D9"])))
    assert "A1: refers to unknown decision D9" in specs.gate(spec, [WORDS])
    known = replace_version(specs.parse(_with("A costly run has a badge", ["D1"])))
    assert specs.gate(known, [WORDS]) == []


def test_an_old_spec_without_the_new_fields_loads_gates_and_shows_its_exact_text() -> None:
    points = [{k: v for k, v in point.items() if k not in {"plain", "decisions"}} for point in POINTS]
    old = specs.load(json.dumps({**SPEC, "points": points}))
    assert old.version == 1
    assert old.points[0].plain == ""
    assert old.points[0].decisions == ()
    assert specs.gate(old, [WORDS]) == []
    assert specs.load(specs.dump(old)) == old


def test_the_questioning_step_is_told_to_check_the_plain_sentence_against_the_exact_wording(tmp_path: Path) -> None:
    record = _record(tmp_path)
    steps.propose_spec(Script({"shape": [_with("A costly run has a badge")]}), record)
    ask = Script({"review": [{"objections": [], "cuts": [], "questions": []}]})
    steps.grill(ask, record, rounds=1)
    assert "plain sentence does not say the same as its text" in ask.calls[0][1]


def replace_version(spec: specs.Spec) -> specs.Spec:
    return replace(spec, version=specs.PLAIN_VERSION)
