from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from yosefactory.app import ALIASES, app
from yosefactory.shape import judge, load
from yosefactory.shape.gate import JudgeOptions

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

type Shaped = Callable[[dict[str, object]], str]

ITEM: dict[str, object] = {"id": "A1", "then": "the list shows two rows", "proof": {"kind": "command", "ref": "yose slot status"}}
WORDS = " ".join(["word"] * 26)


def _ticket(key: str, **fields: object) -> dict[str, object]:
    base: dict[str, object] = {"key": key, "title": f"Ticket {key}", "type": "feature", "size": "s", "intents": ["I1"]}
    return base | {"outcome": "Something a stranger can see.", "acceptance": [ITEM]} | fields


def _ask(key: str) -> dict[str, object]:
    options = [{"id": "yes", "label": "Do it."}, {"id": "no", "label": "Not now."}]
    base: dict[str, object] = {"id": key, "kind": "ask", "class": "contract", "undo": "high", "intents": ["I1"]}
    said: dict[str, object] = {"says": f"Question {key}?", "options": options, "chose": "yes", "why": "It ends with one interface."}
    return base | said | {"cost": "Every caller is rewritten."}


def test_an_ask_may_gate_no_ticket_yet_and_an_answered_question_passes(shaped: Shaped, source_text: str) -> None:
    edits: dict[str, object] = {"decisions.1": _ask("D2"), "intents.1.kind": "explain", "intents.1.answer": "Not yet."}
    verdict = judge(load(shaped(edits)), source_text, options=JudgeOptions())
    assert verdict.ok
    assert verdict.asked == ("D2",)


def test_the_golden_record_passes(shaped: Shaped, source_text: str) -> None:
    verdict = judge(load(shaped({})), source_text, options=JudgeOptions())
    assert verdict.ok
    assert verdict.findings == ()
    assert [(t.key, t.state, t.waits_on) for t in verdict.tickets] == [("T1", "ready", ())]
    assert (verdict.asked, verdict.parked) == ((), ())


OPTION = {"id": "read-gate-summary", "label": "Read the step records the gate already writes."}
CLAUSES: list[tuple[str, dict[str, object]]] = [
    ("source", {"source.sha256": "0" * 64}),
    ("quote", {"intents.0.quote": "  "}),
    ("quote", {"intents.1.quote": "create fewer cubes"}),
    ("coverage", {"tickets": []}),
    ("coverage", {"tickets.0.intents": [], "intents.0.note": "Already ticketed."}),
    ("coverage", {"tickets.0.intents": ["I1", "I9"]}),
    ("coverage", {"tickets.0.intents": ["I1", "I2"]}),
    ("coverage", {"decisions.0.intents": ["I9"]}),
    ("acceptance", {"tickets.0.acceptance": []}),
    ("acceptance", {"tickets.0.acceptance": [ITEM, ITEM]}),
    ("acceptance", {"tickets.0.acceptance.0.then": " "}),
    ("acceptance", {"tickets.0.acceptance.0.then": "the list Works"}),
    ("acceptance", {"tickets.0.acceptance.0.then": "the output is as  expected"}),
    ("acceptance", {"tickets.0.acceptance.0.proof.ref": ""}),
    ("acceptance", {"tickets.0.acceptance.0.proof.observes": ...}),
    ("acceptance", {"tickets.0.acceptance.0.proof.kind": "owner-look"}),
    ("acceptance", {"tickets.0.type": "bug"}),
    ("reference", {"tickets.0.rests_on": ["D9"]}),
    ("reference", {"tickets.0.gated_by": ["D9"]}),
    ("reference", {"tickets.0.gated_by": ["D1"]}),
    ("reference", {"decisions.1": _ask("D2"), "tickets.0.gated_by": ["D2"], "tickets.0.rests_on": ["D2"]}),
    ("reference", {"tickets.0.start_after": ["T9"]}),
    ("reference", {"tickets.0.start_after": ["T1"]}),
    ("reference", {"tickets.0.outcome": "Writes /Users/me/notes.txt."}),
    ("reference", {"tickets.0.acceptance.0.proof.ref": "cat ~/out.txt"}),
    ("reference", {"tickets.0.names": ["C:\\tools\\yose.exe"]}),
    ("reference", {"tickets.0.non_goals": ["Anything under /home/claude."]}),
    ("cycle", {"tickets": [_ticket("T1", start_after=["T2"]), _ticket("T2", start_after=["T3"]), _ticket("T3", start_after=["T1"])]}),
    ("size", {"tickets.0.non_goals": [f"Not {i}." for i in range(60)]}),
    ("size", {"tickets": [_ticket("T1"), _ticket("T2", title="Ticket T1")]}),
    ("decision", {"decisions.0.options": [OPTION]}),
    ("decision", {"decisions.0.options": [OPTION, OPTION, {"id": "other", "label": "Another way."}]}),
    ("decision", {"decisions.0.chose": "neither"}),
    ("decision", {"decisions.0.why": ""}),
    ("decision", {"decisions.0.says": WORDS}),
    ("decision", {"decisions.0.options.1.label": WORDS}),
    ("decision", {"decisions.0.class": "money"}),
    ("decision", {"decisions.0.undo": "high"}),
    ("decision", {"decisions.0.class": "target"}),
    ("decision", {"decisions.0.class": "contract", "decisions.0.undo": "medium"}),
    ("decision", {"decisions.1": _ask("D2") | {"class": "none", "undo": "low"}}),
    ("decision", {"decisions.1": _ask("D2") | {"class": "time", "undo": "low"}}),
    ("decision", {"decisions.1": _ask("D2") | {"cost": " "}}),
    ("decision", {"decisions.1": {k: v for k, v in _ask("D2").items() if k != "cost"}}),
    ("coverage", {"decisions.0.intents": []}),
    ("coverage", {"intents.1.kind": "explain"}),
    ("coverage", {"intents.1.kind": "status", "intents.1.answer": " "}),
]


@pytest.mark.parametrize(("rule", "edits"), CLAUSES)
def test_one_broken_clause_fires_exactly_its_rule(shaped: Shaped, source_text: str, rule: str, edits: dict[str, object]) -> None:
    verdict = judge(load(shaped(edits)), source_text, options=JudgeOptions())
    assert not verdict.ok
    assert {f.rule for f in verdict.findings} == {rule}


STAKES: list[tuple[dict[str, object], list[str]]] = [
    ({"decisions.0.class": "money"}, ["class money must be asked"]),
    ({"decisions.0.class": "data-shape", "decisions.0.undo": "medium"}, ["class data-shape must be asked"]),
    ({"decisions.0.class": "time", "decisions.0.undo": "high"}, ["class time must be asked", "undo high must be asked"]),
    ({"decisions.0.undo": "high"}, ["undo high must be asked"]),
    ({"decisions.0.class": "contract"}, []),
    ({"decisions.0.undo": "medium"}, []),
    ({"decisions.1": _ask("D2") | {"class": "none", "undo": "low"}}, ["trivial question: make it a default"]),
    ({"decisions.1": _ask("D2") | {"class": "data-shape", "undo": "low"}}, ["trivial question: make it a default"]),
    ({"decisions.1": _ask("D2") | {"class": "none", "undo": "medium"}}, []),
    ({"decisions.1": _ask("D2") | {"class": "outside", "undo": "low"}}, []),
    ({"decisions.1": _ask("D2") | {"cost": ""}}, ["ask without cost"]),
]


@pytest.mark.parametrize(("edits", "whys"), STAKES)
def test_a_question_is_asked_only_when_a_wrong_default_would_cost(
    shaped: Shaped, source_text: str, edits: dict[str, object], whys: list[str]
) -> None:
    assert [f.why for f in judge(load(shaped(edits)), source_text, options=JudgeOptions()).findings] == whys


def test_what_stays_inside_the_limits_passes(shaped: Shaped, source_text: str) -> None:
    edits: dict[str, object] = {
        "decisions.0.says": WORDS.removeprefix("word "),
        "decisions.0.undo": "medium",
        "tickets.0.acceptance.0.then": "the goods list shows the networking total",
        "tickets.0.type": "bug",
        "tickets.0.acceptance.0.keeps": True,
    }
    assert judge(load(shaped(edits)), source_text, options=JudgeOptions()).findings == ()
    assert judge(load(shaped({"tickets": [], "intents.0.note": "Dropped."})), source_text, options=JudgeOptions()).ok
    research: dict[str, object] = {"tickets.0.type": "research", "tickets.0.acceptance.0.proof.kind": "owner-look"}
    assert judge(load(shaped(research)), source_text, options=JudgeOptions()).ok


def test_a_cycle_is_reported_once_with_its_tickets(shaped: Shaped, source_text: str) -> None:
    tickets = [_ticket("T1", start_after=["T2"]), _ticket("T2", start_after=["T1"]), _ticket("T3", start_after=["T1"])]
    (finding,) = judge(load(shaped({"tickets": tickets})), source_text, options=JudgeOptions()).findings
    assert (finding.rule, finding.where, finding.why) == ("cycle", "T1", "start_after cycle: T1 -> T2 -> T1")


def _queue(shaped: Shaped) -> str:
    tickets = [
        _ticket("T1", gated_by=["D2", "D3"]),
        _ticket("T2", gated_by=["D3"]),
        _ticket("T3", gated_by=["D4"]),
        _ticket("T4", gated_by=["D5"]),
        _ticket("T5", rests_on=["D1"]),
    ]
    return shaped(
        {"decisions.1": _ask("D2"), "decisions.2": _ask("D3"), "decisions.3": _ask("D4"), "decisions.4": _ask("D5"), "tickets": tickets}
    )


def test_asks_are_ordered_by_tickets_gated_and_capped_at_three(shaped: Shaped, source_text: str) -> None:
    record = load(_queue(shaped))
    verdict = judge(record, source_text, options=JudgeOptions())
    assert verdict.ok
    assert verdict.asked == ("D3", "D2", "D4")
    assert verdict.parked == ("D5",)
    assert [(t.state, t.waits_on) for t in verdict.tickets] == [
        ("held", ("D2", "D3")),
        ("held", ("D3",)),
        ("held", ("D4",)),
        ("held", ("D5",)),
        ("ready", ()),
    ]
    one = judge(record, source_text, options=JudgeOptions(max_questions=1))
    assert (one.asked, one.parked) == (("D3",), ("D2", "D4", "D5"))


def test_an_answer_releases_what_it_gated(shaped: Shaped, source_text: str) -> None:
    record = load(_queue(shaped))
    verdict = judge(record, source_text, {"D3": "no", "D9": "from another intake"}, options=JudgeOptions())
    assert verdict.ok
    assert (verdict.asked, verdict.parked) == (("D2", "D4", "D5"), ())
    assert [(t.key, t.state, t.waits_on) for t in verdict.tickets][:2] == [("T1", "held", ("D2",)), ("T2", "ready", ())]
    done = judge(record, source_text, {"D2": "yes", "D3": "yes", "D4": "no", "D5": "yes"}, options=JudgeOptions())
    assert done.asked == ()
    assert {t.state for t in done.tickets} == {"ready"}


def test_an_answer_that_is_no_option_is_a_finding_and_releases_nothing(shaped: Shaped, source_text: str) -> None:
    verdict = judge(load(_queue(shaped)), source_text, {"D3": "maybe"}, options=JudgeOptions())
    assert [(f.rule, f.where) for f in verdict.findings] == [("decision", "D3")]
    assert verdict.asked[0] == "D3"
    assert verdict.tickets[1].state == "held"


async def _cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, object]]:
    code = await (await app.cli(aliases=ALIASES)).run(list(argv))
    out: object = json.loads(capsys.readouterr().out)
    assert isinstance(out, dict)
    return code, out


async def test_the_verb_judges_an_intake_folder(
    shaped: Shaped, source_text: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "source.txt").write_bytes(source_text.encode())
    (tmp_path / "record.json").write_text(_queue(shaped), encoding="utf-8")
    code, out = await _cli(capsys, "shape", "gate", "--intake", str(tmp_path))
    assert code == 0
    assert (out["ok"], out["findings"], out["asked"], out["parked"]) == (True, [], ["D3", "D2", "D4"], ["D5"])
    assert out["tickets"] == [
        {"key": "T1", "state": "held", "waits_on": ["D2", "D3"]},
        {"key": "T2", "state": "held", "waits_on": ["D3"]},
        {"key": "T3", "state": "held", "waits_on": ["D4"]},
        {"key": "T4", "state": "held", "waits_on": ["D5"]},
        {"key": "T5", "state": "ready", "waits_on": []},
    ]
    assert "D3. Question D3?\n   Mine: Do it. Or: B Not now\n" in str(out["digest"])
    assert "D3. Question D3?\nA. Do it. (recommended: It ends with one interface.)\n" in str(out["full_digest"])
    assert out["reviewed"] is False
    assert "NOT checked by a second reader." in str(out["digest"])

    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({"D3": "yes"}), encoding="utf-8")
    _, out = await _cli(capsys, "shape", "gate", "--intake", str(tmp_path), "--answers", str(answers))
    assert out["asked"] == ["D2", "D4", "D5"]


async def test_the_verb_reports_a_malformed_record_as_a_shape_finding(
    shaped: Shaped, source_text: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "source.txt").write_bytes(source_text.encode())
    (tmp_path / "record.json").write_text(shaped({"tickets.0.files": ["src/x.py"]}), encoding="utf-8")
    code, out = await _cli(capsys, "shape", "gate", "--intake", str(tmp_path))
    assert code == 0
    assert out["ok"] is False
    assert out["findings"] == [{"rule": "shape", "where": "record.json", "why": "tickets[0].files: unknown key"}]
    assert out["tickets"] == []
    assert (out["reviewed"], out["digest"]) == (False, out["full_digest"])


async def test_the_verb_keeps_the_source_bytes(shaped: Shaped, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "source.txt").write_bytes(b"one\r\ntwo\r\n")
    (tmp_path / "record.json").write_text(shaped({}), encoding="utf-8")
    _, out = await _cli(capsys, "shape", "gate", "--intake", str(tmp_path))
    raw = out["findings"]
    assert isinstance(raw, list)
    findings: list[dict[str, object]] = raw
    assert {f["rule"] for f in findings} == {"source", "quote"}
