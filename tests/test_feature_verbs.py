from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from yosefactory.feature.intents import IntentError, submit
from yosefactory.feature.record import ENV, Question, Record
from yosefactory.feature.verbs import FeatureVerbs

if TYPE_CHECKING:
    from pathlib import Path


WORDS = "when a run burns way more tokens than usual I want the board to show a badge"


def _spec(quote: str, *, mode: str = "asked") -> str:
    return json.dumps(
        {
            "title": "Badge",
            "intents": [{"id": "I1", "quote": quote}],
            "decisions": [{"id": "D1", "text": "threshold", "cost": "cheap", "mode": mode, "value": "", "default": "2x"}],
            "points": [{"id": "A1", "text": "badge shows", "proof": "look"}],
        }
    )


def test_a_tool_can_run_the_whole_shaping_conversation_through_the_verbs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV, str(tmp_path / "records"))
    repo = str(tmp_path / "demo")
    verbs = FeatureVerbs()
    feature = str(verbs.feature_new(repo)["feature"])
    verbs.feature_say(feature, WORDS, "coordinator", repo)
    refused = verbs.feature_spec(feature, _spec("something never said"), repo)
    assert refused["kept"] is False
    kept = verbs.feature_spec(feature, _spec("I want the board to show a badge"), repo)
    assert kept["kept"] is True
    assert verbs.feature_go(feature, "coordinator", "main", 1.0, repo)["gone"] is False
    asked = verbs.feature_next(feature, repo)["questions"]
    assert asked == [{"id": "D1", "text": "threshold", "options": [], "cost": "cheap"}]
    assert verbs.feature_answer(feature, "D1", "twice the median", "coordinator", repo)["questions"] == []
    assert verbs.feature_go(feature, "coordinator", "main", 1.0, repo)["gone"] is True
    shown = verbs.feature_show(feature, repo)
    assert shown["go"] is True
    assert shown["revision"] == 1


def test_the_words_are_stored_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV, str(tmp_path / "records"))
    verbs = FeatureVerbs()
    feature = str(verbs.feature_new(str(tmp_path / "demo"))["feature"])
    verbs.feature_say(feature, "  odd   spacing\nand a second line ", "owner", str(tmp_path / "demo"))
    stored = next((tmp_path / "records").rglob("001.txt"))
    assert stored.read_text(encoding="utf-8") == "  odd   spacing\nand a second line "


def _record_with_spec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[FeatureVerbs, str, str, Record]:
    monkeypatch.setenv(ENV, str(tmp_path / "records"))
    repo = str(tmp_path / "demo")
    verbs = FeatureVerbs()
    feature = str(verbs.feature_new(repo)["feature"])
    verbs.feature_say(feature, WORDS, "coordinator", repo)
    verbs.feature_spec(feature, _spec("I want the board to show a badge"), repo)
    return verbs, repo, feature, Record(tmp_path / "records", "demo", feature)


def test_owner_intents_are_checked_and_kept_only_in_the_private_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, _, feature, record = _record_with_spec(tmp_path, monkeypatch)
    assert submit(record, {"kind": "look", "point": "A1", "text": "looks right", "tip": "t"})["state"] == "pending"
    assert submit(record, {"kind": "waive", "point": "A1", "text": "not worth proving", "tip": "t"})["kind"] == "waive"
    bads: tuple[dict[str, object], ...] = (
        {"kind": "waive", "point": "A1", "text": "", "tip": "t"},
        {"kind": "waive", "point": "A1", "text": "no tip"},
        {"kind": "approve"},
        {"kind": "waive", "point": "A9", "text": "x", "tip": "t"},
        {"kind": "send_back", "comments": [{"type": "nit", "text": "x"}]},
        {"kind": "merge"},
    )
    for bad in bads:
        with pytest.raises(IntentError):
            submit(record, bad)
    rows = [json.loads(line) for line in (record.dir / "intents.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["kind"] for r in rows] == ["look", "waive"]
    assert all(r["feature"] == feature for r in rows)


def test_a_look_is_refused_for_a_point_that_has_a_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, _, _, record = _record_with_spec(tmp_path, monkeypatch)
    spec = record.spec()
    assert spec is not None
    record.write_spec(replace(spec, points=(replace(spec.points[0], proof="test", command=("true",)),)))
    with pytest.raises(IntentError, match="only a point whose proof is a look"):
        submit(record, {"kind": "look", "point": "A1", "text": "fine", "tip": "t"})


def test_an_answer_to_a_question_that_shares_its_id_with_a_decision_is_kept_in_both_and_logged_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV, str(tmp_path / "records"))
    repo = str(tmp_path / "demo")
    verbs = FeatureVerbs()
    feature = str(verbs.feature_new(repo)["feature"])
    verbs.feature_say(feature, WORDS, "coordinator", repo)
    verbs.feature_spec(feature, _spec("I want the board to show a badge"), repo)
    record = Record(tmp_path / "records", "demo", feature)
    record.ask(Question("D1", "which threshold?", (), "costly"))
    refused = verbs.feature_go(feature, "coordinator", "main", 1.0, repo)
    assert refused["gone"] is False
    problems = refused["problems"]
    joined = " | ".join(map(str, problems)) if isinstance(problems, list) else ""
    assert "which threshold?" in joined
    assert "yose feature answer" in joined
    verbs.feature_answer(feature, "D1", "twice the median", "coordinator", repo)
    assert [q.answer for q in record.questions()] == ["twice the median"]
    spec = record.spec()
    assert spec is not None
    assert spec.decisions[0].value == "twice the median"
    assert [w for w, _ in record.provenance() if w == "answer/D1"] == ["answer/D1"]
    assert verbs.feature_go(feature, "coordinator", "main", 1.0, repo)["gone"] is True
