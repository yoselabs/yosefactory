from __future__ import annotations

from typing import TYPE_CHECKING

from tests.feature.test_runner_builder import TOOLS
from yosefactory.feature.gitrun import git
from yosefactory.feature.real import build_world, settings_for
from yosefactory.feature.record import Record

if TYPE_CHECKING:
    from pathlib import Path


def test_the_feature_table_in_yose_toml_sets_commands_and_slots(tmp_path: Path) -> None:
    (tmp_path / "yose.toml").write_text('[feature]\nprepare = ["just", "setup"]\nslots = 3\nfull = "nope"\n', encoding="utf-8")
    cfg = settings_for(tmp_path)
    assert cfg.argv("prepare", ("x",)) == ("just", "setup")
    assert cfg.argv("full", ("just", "check")) == ("just", "check")
    assert cfg.number("slots", 2) == 3


def test_the_real_world_is_assembled_from_the_libraries(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    record = Record(tmp_path / "records", "repo", "F-20261231-0001")
    stub = tmp_path / "bin" / "bd"
    stub.parent.mkdir()
    stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    stub.chmod(0o755)
    world = build_world(tmp_path, record, {"PATH": f"{stub.parent}:{TOOLS}", "HOME": str(tmp_path)})
    assert world.slots == 2
    assert world.ask is not None
    assert type(world.builder).__name__ == "RunnerBuilder"
