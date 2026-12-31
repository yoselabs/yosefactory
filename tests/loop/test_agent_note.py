from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from any_workflow import compile_plan, load

from yosefactory.loop.agent_note import NAME, collect
from yosefactory.loop.findings import parse_agent_notes
from yosefactory.runner import Context
from yosefactory.steps import STEPS

RUN = "t-1-1"
DIRECT = Path(__file__).resolve().parents[2] / "workflows" / "direct.yaml"


class Layout:
    def __init__(self, root: Path) -> None:
        self.slot = root / ".yose" / "slots" / "s1"
        self.note_dir = self.slot / ".yose"
        self.note_dir.mkdir(parents=True)
        self.run_dir = root / ".yose" / "loop" / "runs" / RUN
        self.run_dir.mkdir(parents=True)
        self.kept = self.run_dir / "agent-findings.json"
        self.note = self.note_dir / NAME

    def write(self, text: str) -> None:
        self.note.write_text(text, encoding="utf-8")


@pytest.fixture
def lay(tmp_path: Path) -> Layout:
    return Layout(tmp_path)


def test_a_plain_note_is_cleaned_and_kept_where_the_loop_reads_it(lay: Layout) -> None:
    lay.write('{"summary": "The cache test is flaky see /home/me/x and https://e.example/p"}')
    assert collect(lay.slot, RUN) == "note kept"
    kept = json.loads(lay.kept.read_text())["summary"]
    assert kept == "The cache test is flaky see [path] and [link]"
    assert parse_agent_notes(lay.kept.read_text()) == kept


def test_no_note_is_no_problem(lay: Layout) -> None:
    assert collect(lay.slot, RUN) == "no note"
    assert not lay.kept.exists()


def test_a_link_in_its_place_is_not_followed(lay: Layout, tmp_path: Path) -> None:
    secret = tmp_path / "secret.json"
    secret.write_text('{"summary": "from outside the slot"}')
    lay.note.symlink_to(secret)
    assert collect(lay.slot, RUN) == "no note"
    assert not lay.kept.exists()


def test_a_linked_folder_in_its_place_is_not_followed(lay: Layout, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    (other / NAME).write_text('{"summary": "from another folder"}')
    lay.note.unlink(missing_ok=True)
    lay.note_dir.rmdir()
    lay.note_dir.symlink_to(other)
    assert collect(lay.slot, RUN) == "no note"
    assert not lay.kept.exists()


def test_a_pipe_in_its_place_does_not_block(lay: Layout) -> None:
    os.mkfifo(lay.note)
    assert collect(lay.slot, RUN) == "no note"


def test_a_folder_in_its_place_is_refused(lay: Layout) -> None:
    lay.note.mkdir()
    assert collect(lay.slot, RUN) == "no note"


def test_a_huge_file_is_refused_unread(lay: Layout) -> None:
    with lay.note.open("wb") as out:
        out.truncate(5 * 1024**3)
    assert collect(lay.slot, RUN) == "no note"
    assert not lay.kept.exists()


@pytest.mark.parametrize("raw", ["not json", "[]", '{"summary": 5}', '{"summary": ""}', "{", '{"summary": "\\ud800"}'])
def test_a_note_in_the_wrong_shape_is_dropped(lay: Layout, raw: str) -> None:
    lay.write(raw)
    assert collect(lay.slot, RUN) == "no note"
    assert not lay.kept.exists()


def test_undecodable_bytes_are_dropped(lay: Layout) -> None:
    lay.note.write_bytes(b'{"summary": "\xff\xfe"}')
    assert collect(lay.slot, RUN) == "no note"


def test_a_run_the_loop_does_not_know_keeps_nothing(lay: Layout) -> None:
    lay.write('{"summary": "x is broken"}')
    assert collect(lay.slot, "someone-else-1") == "no note"


def test_a_slot_outside_the_state_folder_keeps_nothing(tmp_path: Path) -> None:
    slot = tmp_path / "elsewhere"
    (slot / ".yose").mkdir(parents=True)
    (slot / ".yose" / NAME).write_text('{"summary": "x is broken"}')
    assert collect(slot, RUN) == "no note"


def test_a_planted_link_where_the_note_is_kept_is_not_written_through(lay: Layout, tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    victim.write_text("keep")
    lay.kept.symlink_to(victim)
    lay.write('{"summary": "x is broken"}')
    collect(lay.slot, RUN)
    assert victim.read_text() == "keep"


def test_the_step_never_fails_the_run(lay: Layout) -> None:
    os.mkfifo(lay.note)
    node = next(s.node for s in compile_plan(load(DIRECT.read_text())).steps if s.node.id == "note")
    assert node.final
    outcome = STEPS["agent_note"](node, Context("t", lay.slot, {}, "", 1, RUN))
    assert outcome.ok
