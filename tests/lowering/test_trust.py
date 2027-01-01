from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from yosefactory.lowering import report, trust

if TYPE_CHECKING:
    from pathlib import Path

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


RECORDS = (".config/constructs.json", ".config/escapes.json", ".config/rule-floor.json")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args),
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str], message: str = "c") -> str:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    return repo, _commit(repo, {RECORD: '{"a src/x.py": 2}\n', ".config/blueprint.toml": "x = 1\n", "src/x.py": "x = 1\n"})


def _paths(repo: Path, base: str) -> tuple[str, ...]:
    return tuple(_git(repo, "diff", "--name-only", "--no-renames", base, "HEAD").splitlines())


def _spared(repo: Path, base: str) -> frozenset[str]:
    return trust.exemption(repo, base, _git(repo, "rev-parse", "HEAD"), _paths(repo, base))


def test_a_trusted_lowering_commit_exempts_the_records_and_nothing_else(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    _commit(repo, {"src/x.py": "x = 2\n"})
    trust.remember(_commit(repo, {RECORD: '{"a src/x.py": 1}\n'}))
    assert _spared(repo, base) == {RECORD}


def test_an_agent_commit_to_config_before_or_after_a_trusted_one_holds_everything(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    _commit(repo, {".config/blueprint.toml": "x = 2\n"})
    trust.remember(_commit(repo, {RECORD: '{"a src/x.py": 1}\n'}))
    assert _spared(repo, base) == frozenset()
    after_base = _git(repo, "rev-parse", "HEAD")
    _commit(repo, {".config/blueprint.toml": "x = 3\n"})
    assert _spared(repo, after_base) == frozenset()
    assert _spared(repo, base) == frozenset()


def test_an_agent_commit_to_a_record_itself_is_not_exempt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    _commit(repo, {RECORD: '{"a src/x.py": 0}\n'})
    assert _spared(repo, base) == frozenset()


def test_an_amended_trusted_commit_is_no_longer_trusted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    trust.remember(_commit(repo, {RECORD: '{"a src/x.py": 1}\n'}))
    assert _spared(repo, base) == {RECORD}
    _git(repo, "commit", "-q", "--amend", "-m", "amended")
    assert _spared(repo, base) == frozenset()


def test_a_cherry_picked_trusted_commit_is_no_longer_trusted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    lowered = _commit(repo, {RECORD: '{"a src/x.py": 1}\n'})
    trust.remember(lowered)
    _git(repo, "reset", "-q", "--hard", base)
    _commit(repo, {"src/y.py": "y = 1\n"})
    _git(repo, "cherry-pick", lowered)
    assert _spared(repo, base) == frozenset()


def test_a_rebased_trusted_commit_is_no_longer_trusted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    _git(repo, "checkout", "-q", "-b", "work")
    trust.remember(_commit(repo, {RECORD: '{"a src/x.py": 1}\n'}))
    _git(repo, "checkout", "-q", "main")
    moved = _commit(repo, {"src/y.py": "y = 1\n"})
    _git(repo, "checkout", "-q", "work")
    _git(repo, "rebase", "-q", "main")
    assert _spared(repo, moved) == frozenset()
    assert _spared(repo, base) == frozenset()


def test_a_merge_commit_that_brings_in_a_config_change_holds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    _git(repo, "checkout", "-q", "-b", "side")
    side = _commit(repo, {".config/blueprint.toml": "x = 9\n"})
    _git(repo, "checkout", "-q", "main")
    _commit(repo, {"src/z.py": "z = 1\n"})
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
    assert _spared(repo, base) == frozenset()
    trust.remember(side)
    assert _spared(repo, base) == frozenset()


def test_a_merge_of_a_trusted_lowering_is_still_held_because_the_merge_is_not_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    _git(repo, "checkout", "-q", "-b", "side")
    trust.remember(_commit(repo, {RECORD: '{"a src/x.py": 1}\n'}))
    _git(repo, "checkout", "-q", "main")
    _commit(repo, {"src/z.py": "z = 1\n"})
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
    assert _spared(repo, base) == frozenset()


def test_a_trusted_commit_that_also_changes_another_config_file_holds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    trust.remember(_commit(repo, {RECORD: '{"a src/x.py": 1}\n', ".config/blueprint.toml": "x = 5\n"}))
    assert _spared(repo, base) == frozenset()


@pytest.mark.parametrize(
    "stored",
    [
        None,
        "",
        "not json\n",
        '{"commit": "abc"}\n',
        '{"commit": "%s", "extra": 1}\n',
        '["%s"]\n',
        '{"commit": "%s"}\nnot json\n',
        '{"commit": 5}\n',
    ],
)
def test_a_missing_or_damaged_trusted_list_trusts_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stored: str | None) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    lowered = _commit(repo, {RECORD: '{"a src/x.py": 1}\n'})
    if stored is not None:
        store = tmp_path / "state" / "yose" / "lowered-commits.jsonl"
        store.parent.mkdir(parents=True)
        store.write_text(stored.replace("%s", lowered), encoding="utf-8")
    assert trust.trusted() == frozenset()
    assert _spared(repo, base) == frozenset()


def test_a_directory_in_place_of_the_list_trusts_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    _commit(repo, {RECORD: '{"a src/x.py": 1}\n'})
    (tmp_path / "state" / "yose" / "lowered-commits.jsonl").mkdir(parents=True)
    assert _spared(repo, base) == frozenset()


def test_nothing_is_exempt_when_no_record_changed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, base = _repo(tmp_path, monkeypatch)
    _commit(repo, {"src/x.py": "x = 2\n"})
    assert _spared(repo, base) == frozenset()
