from __future__ import annotations

import json
from typing import TYPE_CHECKING

from yosefactory.feature.record import ENV
from yosefactory.feature.verbs import FeatureVerbs

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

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
    verbs.feature_say(feature, WORDS, repo)
    refused = verbs.feature_spec(feature, _spec("something never said"), repo)
    assert refused["kept"] is False
    kept = verbs.feature_spec(feature, _spec("I want the board to show a badge"), repo)
    assert kept["kept"] is True
    assert verbs.feature_go(feature, "main", 1.0, repo)["gone"] is False
    asked = verbs.feature_next(feature, repo)["questions"]
    assert asked == [{"id": "D1", "text": "threshold", "options": [], "cost": "cheap"}]
    assert verbs.feature_answer(feature, "D1", "twice the median", repo)["questions"] == []
    assert verbs.feature_go(feature, "main", 1.0, repo)["gone"] is True
    shown = verbs.feature_show(feature, repo)
    assert shown["go"] is True
    assert shown["revision"] == 1


def test_the_words_are_stored_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV, str(tmp_path / "records"))
    verbs = FeatureVerbs()
    feature = str(verbs.feature_new(str(tmp_path / "demo"))["feature"])
    verbs.feature_say(feature, "  odd   spacing\nand a second line ", str(tmp_path / "demo"))
    stored = next((tmp_path / "records").rglob("001.txt"))
    assert stored.read_text(encoding="utf-8") == "  odd   spacing\nand a second line "
