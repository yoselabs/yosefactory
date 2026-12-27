"""The v3 check verb lives in its own module behind the dispatcher (lane C seam)."""

import os
import sys
from pathlib import Path
from shutil import copytree

import pytest
from stream_proc import capture
from tests.review.test_v3_receipts import persist_snapshot, shop
from tests.v3_records import record_answer

from ogy.adapters import cli, cli_check, cli_put, cli_show
from ogy.adapters.cli import run
from ogy.entries.model import Record

POND = Path(__file__).parents[2] / "tests/fixtures/v3/pet-shop/entries"


@pytest.mark.parametrize("verb, module", [("check", cli_check), ("put", cli_put), ("show", cli_show)], ids=["check", "put", "show"])
def test_verb_is_declared_by_its_module(capsys, monkeypatch, verb, module):
    """The app takes each verb from its own module, and the command line lists it with its first line."""
    assert verb == module.NAME
    assert verb in {tool.name for tool in cli.app().build_tools()}
    monkeypatch.setenv("NO_COLOR", "1")  # a forced colour would put escapes between the verb and its help
    monkeypatch.setenv("PYTHON_COLORS", "0")
    assert run(["--help"]) == 0
    first_line = next(iter((getattr(module, verb.capitalize()).__dict__[verb].__doc__ or "").strip().splitlines()))
    assert f"{verb} {first_line}" in " ".join(capsys.readouterr().out.split())


def test_check_ready_rejects_empty_selection(tmp_path, capsys):
    """An empty --ready value is refused at parse time with exit 2."""
    assert run(["check", str(copytree(POND, tmp_path / "shop" / "entries")), "--ready", " "]) == 2
    assert "non-empty" in capsys.readouterr().err


def test_check_help_changes_nothing(capsys):
    """check --help prints usage and exits 0."""
    assert run(["check", "--help"]) == 0
    assert "--ready" in capsys.readouterr().out


UNBUILT = "not checked: V1a evidence freshness (not built)"


def test_ready_discloses_unbuilt_checks_when_the_repository_is_refused(tmp_path, capsys):
    """A --repo that is no repository exits 3, and the unbuilt checks are still named."""
    elsewhere = tmp_path / "plain"
    elsewhere.mkdir()
    assert run(["check", "--repo", str(elsewhere), str(copytree(POND, tmp_path / "shop" / "entries")), "--ready", "flow/launch"]) == 3
    out = capsys.readouterr().err
    assert "repository unavailable" in out
    assert out.count(UNBUILT) == 1


def test_ready_discloses_unbuilt_checks_when_a_load_fails(tmp_path, capsys):
    """An unreadable entry exits 3 as corrupt, and the unbuilt checks are still named."""
    shop = copytree(POND, tmp_path / "shop" / "entries")
    (next((shop / "pain").glob("*.yml"))).write_text("kind: [unclosed\n")
    assert run(["check", str(shop), "--ready", "flow/launch"]) == 3
    out = capsys.readouterr().err
    assert "Integrity corrupt" in out
    assert out.count(UNBUILT) == 1


def test_a_refused_run_without_ready_does_not_claim_unbuilt_checks(tmp_path, capsys):
    shop = copytree(POND, tmp_path / "shop" / "entries")
    (next((shop / "pain").glob("*.yml"))).write_text("kind: [unclosed\n")
    assert run(["check", str(shop)]) == 3
    assert UNBUILT not in capsys.readouterr().err


def test_check_prints_the_same_bytes_in_every_process(tmp_path):
    """Each process hashes strings its own way; the order of the lines must not come from that."""
    snapshot = shop()
    snapshot.add(Record({"kind": "area", "id": "shop", "area": "shop", "says": "Placing animals in homes."}))
    snapshot.add(Record({"kind": "pain", "id": "waits", "area": "shop", "says": "Animals wait."}))
    for number in range(8):
        question = {"kind": "decision", "id": f"q-{number}", "area": "shop", "because": ["pain/waits"]}
        question |= {"says": f"Question {number}?", "options": [{"id": "yes"}]}
        snapshot.add(Record(question))
        record_answer(snapshot, f"decision/q-{number}", "yes", identity=f"answer-{number}")
    root = tmp_path / "entries"
    persist_snapshot(root, snapshot)
    command = [sys.executable, "-m", "ogy", "check", str(root)]
    runs = [capture(command, env={**os.environ, "PYTHONHASHSEED": seed}, timeout=60) for seed in ("1", "2", "3")]
    assert runs[0].out.count(b"settled on this snapshot") >= 8, runs[0].err_text
    assert len({(done.exit, done.out) for done in runs}) == 1
