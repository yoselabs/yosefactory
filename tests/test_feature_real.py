from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.feature.ports import Item
from yosefactory.feature.real import build_world, settings_for, worker_prompt
from yosefactory.feature.record import Record
from yosefactory.feature.stand_ins import git

if TYPE_CHECKING:
    from pathlib import Path


def test_the_feature_table_in_yose_toml_sets_commands_and_slots(tmp_path: Path) -> None:
    (tmp_path / "yose.toml").write_text('[feature]\nquick = ["just", "lint"]\nslots = 3\nfull = "nope"\n', encoding="utf-8")
    cfg = settings_for(tmp_path)
    assert cfg.argv("quick", ("x",)) == ("just", "lint")
    assert cfg.argv("full", ("just", "check")) == ("just", "check")
    assert cfg.number("slots", 2) == 3


def test_the_worker_is_told_the_brief_the_acceptance_and_earlier_failures_only() -> None:
    item = Item("F-1/T1", "badge", "A1: a badge shows", "write the badge", (), ())
    text = worker_prompt(item, ["red: test_badge failed"])
    assert "write the badge" in text
    assert "A1: a badge shows" in text
    assert "red: test_badge failed" in text
    assert "uncommitted" in text


def test_the_real_world_is_assembled_from_the_libraries(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    record = Record(tmp_path / "records", "repo", "F-20261231-0001")
    world = build_world(tmp_path, record, {"PATH": "/usr/bin", "HOME": str(tmp_path)})
    assert world.slots == 2
    assert world.ask is not None
    assert type(world.builder).__name__ == "SlotBuilder"
