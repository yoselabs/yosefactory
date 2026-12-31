from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

import pytest

from yosefactory.feature.intents import IntentError
from yosefactory.feature.record import Record
from yosefactory.feature.review.serve import MAX_UNSHAPED, FeatureSource

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from yosefactory.feature.controller import World


def _source(tmp_path: Path, token: Callable[[int], str] = secrets.token_hex) -> FeatureSource:
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)

    def never(_record: Record) -> World:
        message = "an idea is recorded without looking at the world"
        raise AssertionError(message)

    return FeatureSource(tmp_path / "records", repo, never, token)


def test_an_idea_is_kept_word_for_word_with_the_owner_as_its_author_and_nothing_is_started(tmp_path: Path) -> None:
    source = _source(tmp_path)
    words = "  make the badge  \n\nlouder, but not   red  "
    made = source.create(words, "")
    record = Record(source.root, source.repo.name, str(made["feature"]))
    assert record.sources() == [words]
    assert record.provenance()[0][1] == "owner"
    assert record.feature_json().title == "make the badge louder, but not red"
    assert record.spec() is None, "no agent ran: nothing is drafted until someone asks for it"


def test_only_a_few_ideas_may_wait_unshaped(tmp_path: Path) -> None:
    source = _source(tmp_path)
    ids = {str(source.create(f"idea {n}", "")["feature"]) for n in range(10) if n < MAX_UNSHAPED}
    assert len(ids) == MAX_UNSHAPED
    with pytest.raises(IntentError) as refused:
        source.create("one more", "")
    assert refused.value.status == 429


def test_two_ideas_never_share_an_id_and_a_stray_folder_or_bad_text_costs_nothing(tmp_path: Path) -> None:
    source = _source(tmp_path)
    (source.root / "features" / source.repo.name / "junk").mkdir(parents=True)
    with pytest.raises(IntentError):
        source.create("bad \ud800 text", "")
    assert source.ids() == [], "the stray folder is ignored and the refused idea left no folder"
    ids = iter(["aaaa", "aaaa", "bbbb"])
    source = _source(tmp_path, lambda _n: next(ids))
    first, second = source.create("one", ""), source.create("two", "")
    assert first["feature"] != second["feature"]
    assert Record(source.root, source.repo.name, str(first["feature"])).sources() == ["one"]
