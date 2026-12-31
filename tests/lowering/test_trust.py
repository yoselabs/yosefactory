from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.lowering import report, trust

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

SHA = "a" * 40
OTHER = "b" * 40
RECORD = ".config/constructs.json"


def test_a_commit_is_trusted_only_once_the_host_has_recorded_it(tmp_path: Path) -> None:
    env = {"XDG_STATE_HOME": str(tmp_path)}
    assert trust.trusted(env) == frozenset()
    trust.remember(SHA, env)
    assert trust.trusted(env) == {SHA}
    assert trust.trusted({"XDG_STATE_HOME": str(tmp_path / "elsewhere")}) == frozenset()


def test_the_log_is_read_per_commit() -> None:
    listed = f"\0{SHA}\n{RECORD}\nsrc/a.py\n\0{OTHER}\nsrc/b.py\n"
    assert trust.parse_log(listed) == {SHA: [RECORD, "src/a.py"], OTHER: ["src/b.py"]}
    assert trust.parse_log("") == {}


def test_nothing_under_config_passes_unless_the_factory_made_it_as_a_lowering() -> None:
    assert trust.foreign({SHA: ["src/a.py"]}, frozenset()) == []
    assert trust.foreign({SHA: [RECORD]}, frozenset({SHA})) == []
    assert trust.foreign({SHA: [RECORD]}, frozenset()) != []
    assert trust.foreign({SHA: [".config/blueprint.toml"]}, frozenset()) != []


def test_a_copied_author_or_message_does_not_make_a_commit_trusted() -> None:
    assert trust.foreign({OTHER: [RECORD]}, frozenset({SHA})) != []


def test_a_trusted_commit_that_also_changes_anything_but_a_record_is_refused() -> None:
    found = trust.foreign({SHA: [RECORD, ".config/ratchets.json"]}, frozenset({SHA}))
    assert [line.split(":")[0] for line in found] == [".config/ratchets.json"]


def test_the_default_store_is_under_the_state_folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    trust.remember(SHA)
    assert trust.trusted() == {SHA}


def test_a_lowered_count_in_a_test_the_same_change_edits_says_so_beside_the_entry() -> None:
    old, new = b'{"test-xfail tests/test_a.py": 1, "broad-except src/x.py": 2}', b'{"broad-except src/x.py": 1}'
    rows = report.changes(
        lambda name: (old, new) if name == RECORD else (None, None), lambda path: (3, 1) if path == "tests/test_a.py" else None
    )
    looked = {str(row["text"]).split(": ")[1].split(":")[0]: row.get("look") for row in rows}
    assert "tests/test_a.py (+3 -1 lines)" in str(looked["test-xfail tests/test_a.py"])
    assert looked["broad-except src/x.py"] is None
    text = report.section(
        lambda name: (old, new) if name == RECORD else (None, None), lambda path: (3, 1) if path == "tests/test_a.py" else None
    )
    assert "LOOK: this change also edits tests/test_a.py" in text
