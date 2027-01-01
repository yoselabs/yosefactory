from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from tests.feature.test_e2e import SPEC, WORDS
from yosefactory.feature.cap import Capped, CapReachedError
from yosefactory.feature.record import Record
from yosefactory.feature.shaping import steps

if TYPE_CHECKING:
    from pathlib import Path

FEATURE = "F-20261231-0002"


def _point(n: int) -> dict[str, object]:
    return {"id": f"A{n}", "text": f"point {n}", "plain": f"Something you can see, number {n}", "proof": "look"}


def _spec(points: int, decisions: list[dict[str, object]] | None = None) -> dict[str, object]:
    return {**SPEC, "points": [_point(n) for n in range(1, points + 1)], "decisions": decisions if decisions is not None else []}


class Script:
    def __init__(self, answers: dict[str, list[object]]) -> None:
        self.answers = {k: list(v) for k, v in answers.items()}
        self.calls: list[tuple[str, str]] = []

    def __call__(self, role: str, prompt: str, /) -> str:
        self.calls.append((role, prompt))
        return json.dumps(self.answers[role].pop(0))


def _record(tmp_path: Path) -> Record:
    record = Record(tmp_path, "r", FEATURE)
    record.say(WORDS, by="coordinator")
    return record


def test_a_small_idea_may_not_become_a_long_list_of_points(tmp_path: Path) -> None:
    record = _record(tmp_path)
    ask = Script({"shape": [_spec(9), _spec(4)]})
    spec, problems = steps.propose_spec(ask, record)
    assert problems == []
    assert len(spec.points) == 4
    assert "at most 5" in ask.calls[1][1]


def test_an_easy_default_is_taken_at_once_and_never_becomes_a_question(tmp_path: Path) -> None:
    record = _record(tmp_path)
    decision: dict[str, object] = {"id": "D1", "text": "rare edge", "cost": "cheap", "mode": "asked", "value": "", "default": "ignore it"}
    spec, _ = steps.propose_spec(Script({"shape": [_spec(2, [decision])]}), record)
    assert (spec.decisions[0].mode, spec.decisions[0].value) == ("defaulted", "ignore it")
    assert steps.next_questions(record) == []


def test_a_small_feature_is_grilled_for_one_round_and_unneeded_points_are_cut_for_free(tmp_path: Path) -> None:
    record = _record(tmp_path)
    steps.propose_spec(Script({"shape": [_spec(4)]}), record)
    ask = Script(
        {
            "review": [
                {
                    "objections": [{"text": "wording", "sure": True}, {"text": "no flag", "sure": False, "changes": "build"}],
                    "cuts": ["A3", "A4", "NOPE"],
                    "questions": [
                        {"id": "Q1", "text": "which repo?", "options": ["a", "b"], "cost": "costly"},
                        {"id": "Q2", "text": "what else?", "options": [], "cost": "costly"},
                    ],
                }
            ]
        }
    )
    result = steps.grill(ask, record)
    assert [role for role, _ in ask.calls] == ["review"]
    assert [p.id for p in result.spec.points] == ["A1", "A2"]
    assert [q.id for q in record.questions()] == ["Q1", "Q2"]


def test_an_objection_changes_only_the_parts_it_names(tmp_path: Path) -> None:
    record = _record(tmp_path)
    steps.propose_spec(Script({"shape": [_spec(3)]}), record)
    patch: dict[str, object] = {
        "points": [{"id": "A2", "text": "point 2, now stricter", "plain": "Something you can see, stricter", "proof": "look"}, _point(4)],
        "remove": ["A3"],
    }
    ask = Script({"review": [{"objections": [{"text": "A2 is vague", "sure": True, "changes": "proof"}]}], "shape": [patch]})
    result = steps.grill(ask, record)
    assert [(p.id, p.text) for p in result.spec.points] == [("A1", "point 1"), ("A2", "point 2, now stricter"), ("A4", "point 4")]
    assert "A1" not in ask.calls[1][1].split("Owner's words")[0]


def test_the_feature_stops_asking_agents_once_its_cap_is_spent(tmp_path: Path) -> None:
    record = _record(tmp_path)

    class Meter:
        spent_usd = 0.0

    meter = Meter()

    def agent(role: str, prompt: str, /) -> str:
        meter.spent_usd += 1.5
        return "{}"

    capped = Capped(agent, meter, record, 2.0)
    capped("shape", "a")
    capped("shape", "b")
    with pytest.raises(CapReachedError, match="cap"):
        capped("shape", "c")


def _task(key: str, serves: str, needs: tuple[str, ...] = ()) -> dict[str, object]:
    return {"key": key, "title": key, "size": "s", "serves": [serves], "touches": [f"{key}.py"], "needs": list(needs), "brief": f"do {key}"}


def test_a_straight_line_of_tasks_becomes_one_task_that_carries_every_proof_command(tmp_path: Path) -> None:
    record = _record(tmp_path)
    proven, _ = steps.propose_spec(Script({"shape": [SPEC]}), record)
    ask = Script({"plan": [{"tasks": [_task("T1", "A1"), _task("T2", "A2", ("T1",))]}]})
    result = steps.split(ask, proven, 2)
    assert [t.key for t in result.tasks] == ["T1"]
    assert result.tasks[0].serves == ("A1", "A2")
    assert "Prove it with" in result.tasks[0].brief
    assert "test -f badge.txt" in result.tasks[0].brief
    assert any("one chain" in w for w in result.warnings)
    assert "2 tasks can run at once" in ask.calls[0][1].replace("2 tasks", "2 tasks")


def test_independent_tasks_stay_apart_and_the_longest_chain_is_reported(tmp_path: Path) -> None:
    record = _record(tmp_path)
    proven, _ = steps.propose_spec(Script({"shape": [SPEC]}), record)
    ask = Script({"plan": [{"tasks": [_task("T1", "A1"), _task("T2", "A2")]}]})
    result = steps.split(ask, proven, 2)
    assert len(result.tasks) == 2
    assert result.chain == 1
