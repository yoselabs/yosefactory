from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from yosefactory.feature.intents import IntentError
from yosefactory.feature.record import Record
from yosefactory.feature.review.serve import MAX_UNSHAPED, FeatureSource

if TYPE_CHECKING:
    from pathlib import Path


def _source(tmp_path: Path) -> FeatureSource:
    repo = tmp_path / "repo"
    repo.mkdir()

    def never(_record: Record) -> object:
        raise AssertionError("an idea is recorded without looking at the world")

    return FeatureSource(tmp_path / "records", repo, never)  # type: ignore[arg-type]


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
