from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

import pytest

from yosefactory.app import ALIASES, app
from yosefactory.shape import RecordError, digest, judge, load, load_review
from yosefactory.shape.gate import JudgeOptions

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

type Bent = Callable[[dict[str, object]], str]

EXTRA: dict[str, object] = {"key": "T9", "verdict": "matches", "asks": ["R1"], "why": "Same ask."}


def test_the_golden_review_loads_and_passes(shaped: Bent, second_reading: Bent, source_text: str) -> None:
    review = load_review(second_reading({}))
    assert (review.schema, review.intake, review.record_sha256) == ("yose.review/1", "2026-12-27-a3f9c21e", "")
    assert [(a.id, a.kind) for a in review.asks] == [("R1", "build"), ("R2", "musing")]
    assert [(t.key, t.verdict, t.asks) for t in review.tickets] == [("T1", "matches", ("R1",))]
    assert (review.missed, review.decisions[0].verdict) == ((), "fine")
    record = load(shaped({}))
    verdict = judge(record, source_text, options=JudgeOptions(review=review))
    assert (verdict.ok, verdict.reviewed) == (True, True)
    assert digest(record, verdict).startswith("Heard 2 things. 1 ticket: 1 ready, 0 waiting. 1 decided for you. 0 questions. Checked by a")
    assert not judge(record, source_text, options=JudgeOptions()).reviewed


@pytest.mark.parametrize(
    ("edits", "message"),
    [
        ({"extra": 1}, r"^extra: unknown key"),
        ({"asks.0.note": "x"}, r"^asks\[0\]\.note: unknown key"),
        ({"tickets.0.files": []}, r"^tickets\[0\]\.files: unknown key"),
        ({"missed.0": {"ask": "R2", "why": "x", "also": 1}}, r"^missed\[0\]\.also: unknown key"),
        ({"decisions.0.pick": "x"}, r"^decisions\[0\]\.pick: unknown key"),
        ({"schema": "yose.review/2"}, r"^schema: must be one of yose\.review/1"),
        ({"asks.0.kind": "wish"}, r"^asks\[0\]\.kind: must be one of"),
        ({"tickets.0.verdict": "fine"}, r"^tickets\[0\]\.verdict: must be one of matches, distorts, not-asked"),
        ({"decisions.0.verdict": "matches"}, r"^decisions\[0\]\.verdict: must be one of fine"),
        ({"record_sha256": ...}, r"^record_sha256: missing"),
        ({"missed": ...}, r"^missed: missing"),
        ({"tickets.0.asks": ...}, r"^tickets\[0\]\.asks: missing"),
        ({"decisions.0.why": ...}, r"^decisions\[0\]\.why: missing"),
        ({"intake": 7}, r"^intake: must be a string"),
        ({"asks.1.id": "R1"}, r"^asks\[1\]\.id: duplicate id 'R1'"),
        ({"tickets.1": EXTRA | {"key": "T1"}}, r"^tickets\[1\]\.key: duplicate id 'T1'"),
        ({"decisions.1": {"id": "D1", "verdict": "fine", "why": ""}}, r"^decisions\[1\]\.id: duplicate id 'D1'"),
    ],
)
def test_a_malformed_review_is_refused_with_its_path(second_reading: Bent, edits: dict[str, object], message: str) -> None:
    with pytest.raises(RecordError, match=message):
        load_review(second_reading(edits))


def test_a_review_that_is_not_a_json_object_is_refused() -> None:
    with pytest.raises(RecordError, match=r"^review: must be an object"):
        load_review("[]")
    with pytest.raises(RecordError, match="not JSON"):
        load_review("{nope")


OBJECTIONS: list[tuple[dict[str, object], tuple[str, str]]] = [
    ({"intake": "2026-12-26-00000000"}, ("review.intake", "review is of intake 2026-12-26-00000000")),
    ({"asks.1.quote": "we should create more cubes now"}, ("R2", "quote is not in the source text")),
    ({"asks.1.quote": " "}, ("R2", "empty quote")),
    ({"tickets": []}, ("T1", "review gives no verdict")),
    ({"tickets.1": EXTRA}, ("T9", "review names unknown ticket")),
    ({"tickets.0.verdict": "distorts", "tickets.0.why": "He asked for live progress."}, ("T1", "He asked for live progress.")),
    ({"tickets.0.verdict": "not-asked", "tickets.0.asks": [], "tickets.0.why": "Nobody asked."}, ("T1", "Nobody asked.")),
    (
        {"missed.0": {"ask": "R2", "why": "No ticket, note or answer mentions cubes."}},
        ("R2", "No ticket, note or answer mentions cubes."),
    ),
    ({"decisions.0.verdict": "should-ask", "decisions.0.why": "It moves data."}, ("D1", "should-ask: It moves data.")),
    ({"decisions.0.verdict": "should-default"}, ("D1", "should-default: Cheap to change.")),
    ({"decisions.0.verdict": "wrong-pick"}, ("D1", "wrong-pick: Cheap to change.")),
    ({"tickets.0.asks": []}, ("T1", "matches names no ask")),
    ({"tickets.0.asks": ["R1", "R9"]}, ("T1", "matches names unknown ask R9")),
]


@pytest.mark.parametrize(("edits", "expected"), OBJECTIONS)
def test_one_objection_is_exactly_one_intent_finding(
    shaped: Bent, second_reading: Bent, source_text: str, edits: dict[str, object], expected: tuple[str, str]
) -> None:
    record = load(shaped({}))
    verdict = judge(record, source_text, options=JudgeOptions(review=load_review(second_reading(edits))))
    assert [(f.rule, f.where, f.why) for f in verdict.findings] == [("intent", *expected)]
    assert verdict.reviewed
    first, summary = digest(record, verdict).splitlines()[:3:2]
    assert first == "NOT READY: 1 findings"
    assert summary.endswith("0 questions."), "neither checked nor unchecked: the finding says which"


def test_a_review_of_another_revision_is_a_finding_when_the_record_digest_is_given(
    shaped: Bent, second_reading: Bent, source_text: str
) -> None:
    record = load(shaped({}))
    review = load_review(second_reading({"record_sha256": "a" * 64}))
    assert judge(record, source_text, options=JudgeOptions(review=review, record_sha256="a" * 64)).ok
    assert judge(record, source_text, options=JudgeOptions(review=review)).ok
    (finding,) = judge(record, source_text, options=JudgeOptions(review=review, record_sha256="b" * 64)).findings
    assert (finding.rule, finding.where, finding.why) == ("intent", "review.record_sha256", "review is of another revision")


async def _gate(folder: Path, capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    assert await (await app.cli(aliases=ALIASES)).run(["shape", "gate", "--intake", str(folder)]) == 0
    out: object = json.loads(capsys.readouterr().out)
    assert isinstance(out, dict)
    return out


async def test_the_verb_reads_the_review_beside_the_record(
    shaped: Bent, second_reading: Bent, source_text: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "source.txt").write_bytes(source_text.encode())
    (tmp_path / "record.json").write_text(shaped({}), encoding="utf-8")
    out = await _gate(tmp_path, capsys)
    assert (out["ok"], out["reviewed"]) == (True, False)
    assert "NOT checked by a second reader." in str(out["digest"])
    assert str(out["full_digest"]).startswith("Heard:\nI1 build: ")

    sha = hashlib.sha256((tmp_path / "record.json").read_bytes()).hexdigest()
    (tmp_path / "review.json").write_text(second_reading({"record_sha256": sha}), encoding="utf-8")
    out = await _gate(tmp_path, capsys)
    assert (out["ok"], out["reviewed"], out["findings"]) == (True, True, [])
    assert " Checked by a second reader.\n" in str(out["digest"])

    (tmp_path / "record.json").write_text(shaped({}) + "\n", encoding="utf-8")
    out = await _gate(tmp_path, capsys)
    assert out["findings"] == [{"rule": "intent", "where": "review.record_sha256", "why": "review is of another revision"}]
    assert (out["ok"], out["reviewed"]) == (False, True)


async def test_the_verb_reports_a_malformed_review_as_one_intent_finding(
    shaped: Bent, second_reading: Bent, source_text: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "source.txt").write_bytes(source_text.encode())
    (tmp_path / "record.json").write_text(shaped({}), encoding="utf-8")
    (tmp_path / "review.json").write_text(second_reading({"tickets.0.verdict": "ok"}), encoding="utf-8")
    out = await _gate(tmp_path, capsys)
    why = "tickets[0].verdict: must be one of matches, distorts, not-asked; got 'ok'"
    assert out["findings"] == [{"rule": "intent", "where": "review.json", "why": why}]
    assert (out["ok"], out["reviewed"]) == (False, False)
    assert str(out["digest"]).startswith(f"NOT READY: 1 findings\nintent review.json: {why}\nHeard 2 things.")
    assert "NOT checked by a second reader." in str(out["digest"])
