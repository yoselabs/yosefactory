"""An id changes only through a move: citations are rewritten, history follows, the old id stays reserved (ogy-b9515)."""

from __future__ import annotations

import pytest
from tests.v3_records import command_answer, files

from ogy.assignments import effective_answers, prescriptions
from ogy.checks import check
from ogy.fingerprints import fingerprint
from ogy.history_events import read_event
from ogy.model import Value, record_data
from ogy.mutations import preview_losses
from ogy.records import thaw_value
from ogy.review_cards import review_cards
from ogy.snapshot import load
from ogy.storage import read_baseline
from ogy.transactions import preview_batch
from ogy.writer import save_batch


def seed(root):
    """Two answered decisions: `second` sets the `says` of `first`; `third` cites `first`; `fourth` is still open."""
    members: list[dict[str, Value]] = [
        {"address": "area/work", "create": {"area": "work", "says": "Work."}},
        {"address": "decision/first", "create": {"area": "work", "says": "Which way?", "options": [{"id": "a"}, {"id": "b"}]}},
        {
            "address": "decision/second",
            "create": {
                "area": "work",
                "says": "Say it how?",
                "options": [{"id": "plain", "sets": {"decision/first": {"says": "Plain way?"}}}, {"id": "other"}],
            },
        },
        {"address": "decision/third", "create": {"area": "work", "says": "Why?", "because": ["decision/first"], "options": [{"id": "x"}]}},
        {"address": "decision/fourth", "create": {"area": "work", "says": "Still open?", "options": [{"id": "y"}, {"id": "z"}]}},
    ]
    batch: Value = {"members": [*members], "inspection": {"absent": [member["address"] for member in members]}}
    assert save_batch(root, read_baseline(root, bootstrap=True), batch).can_save
    assert command_answer(root, "decision/first", "a") == 0
    assert command_answer(root, "decision/second", "plain") == 0


def rename_batch(snapshot, **moves) -> dict[str, Value]:
    members: list[Value] = [{"address": old, "move": {"id": new}} for old, new in moves.items()]
    targets: list[Value] = [{"address": old, "seen": fingerprint(record_data(snapshot.entries[old]))} for old in moves]
    return {"members": members, "inspection": {"targets": targets}}


def rename(root, **moves):
    baseline = read_baseline(root)
    return save_batch(root, baseline, rename_batch(baseline.snapshot, **moves))


def lines(snapshot):
    return sorted(finding.line().split(" snapshot:")[0] for finding in check(snapshot))


@pytest.fixture
def kb(tmp_path):
    root = tmp_path / "entries"
    seed(root)
    return root


def test_move_changes_the_id_and_keeps_kind_and_area(kb):
    before = record_data(load(kb).entries["decision/first"])
    assert rename(kb, **{"decision/first": "primary"}).can_save
    after = load(kb)
    assert not after.errors
    assert "decision/first" not in after.entries
    assert {**record_data(after.entries["decision/primary"]), "id": "first"} == before
    assert not (kb / "decision/first.yml").exists()
    assert (kb / "decision/primary.yml").exists()


def test_every_citation_in_the_snapshot_is_rewritten_in_the_same_write(kb):
    assert rename(kb, **{"decision/first": "primary"}).can_save
    after = load(kb)
    assert after.entries["decision/third"].value("because") == ["decision/primary"]
    option = next(option for option in after.entries["decision/second"].options() if option.text("id") == "plain")
    sets = thaw_value(option.sets())
    assert isinstance(sets, dict)
    assert list(sets) == ["decision/primary"]
    assert "decision/first" not in "".join(path.read_text() for path in kb.rglob("*.yml") if "history" not in path.parts)


def test_renamed_entries_that_cite_each_other_are_rewritten_in_one_pass(kb):
    assert rename(kb, **{"decision/first": "primary", "decision/third": "cause"}).can_save
    after = load(kb)
    assert not after.errors
    assert after.entries["decision/cause"].value("because") == ["decision/primary"]


def test_answers_follow_the_move_and_nothing_reopens(kb):
    open_before = set(review_cards(load(kb), ["decision/fourth"]).card_fingerprints)
    findings_before = [line.replace("decision/first", "decision/primary") for line in lines(load(kb))]
    assert rename(kb, **{"decision/first": "primary"}).can_save
    after = load(kb)
    assert sorted(answer.decision for answer in effective_answers(after)) == ["decision/primary", "decision/second"]
    assert {item.target for item in prescriptions(after)} == {"decision/primary"}
    assert lines(after) == sorted(findings_before)
    assert set(review_cards(after, ["decision/fourth"]).card_fingerprints) == open_before
    assert command_answer(kb, "decision/fourth", "y") == 0


def test_a_moved_answer_still_protects_what_it_prescribed(kb):
    assert rename(kb, **{"decision/first": "primary"}).can_save
    baseline = read_baseline(kb)
    entry = baseline.snapshot.entries["decision/primary"]
    batch: Value = {
        "members": [{"address": "decision/primary", "patch": {"says": "Another way?"}}],
        "inspection": {"targets": [{"address": "decision/primary", "seen": fingerprint(record_data(entry))}]},
    }
    result = save_batch(kb, baseline, batch)
    assert not result.can_save
    assert any("approved meaning" in finding.text for finding in result.findings)


def test_a_second_move_composes_with_the_first(kb):
    assert rename(kb, **{"decision/first": "primary"}).can_save
    assert rename(kb, **{"decision/primary": "main"}).can_save
    after = load(kb)
    assert not after.errors
    assert {item.target for item in prescriptions(after)} == {"decision/main"}
    assert after.entries["decision/third"].value("because") == ["decision/main"]
    assert {"first", "primary"} <= after.reserved_ids


def test_the_old_id_is_never_given_out_again(kb):
    assert rename(kb, **{"decision/first": "primary"}).can_save
    baseline = read_baseline(kb)
    create: Value = {
        "members": [{"address": "decision/first", "create": {"area": "work", "options": [{"id": "a"}]}}],
        "inspection": {"absent": ["decision/first"]},
    }
    assert not save_batch(kb, baseline, create).can_save
    assert not rename(kb, **{"decision/fourth": "first"}).can_save


def test_a_move_is_not_a_loss(kb):
    baseline, before = read_baseline(kb), files(kb)
    preview = preview_batch(baseline.snapshot, rename_batch(baseline.snapshot, **{"decision/first": "primary"}))
    assert preview.snapshot is not None
    assert preview_losses(baseline.snapshot, preview.snapshot, preview.members) == {}
    assert files(kb) == before


@pytest.mark.parametrize(
    ("moves", "message"),
    [
        ({"decision/first": "second"}, "already used or reserved"),
        ({"decision/nowhere": "somewhere"}, "changed or is missing"),
        ({"decision/first": "first"}, "already used or reserved"),
        ({"decision/first": "Bad Id"}, "new id"),
        ({"area/work": "labour"}, "bare id"),
        ({"decision/first": "same", "decision/fourth": "same"}, "already used or reserved"),
        ({"decision/first": "fourth", "decision/fourth": "first"}, "already used or reserved"),
    ],
)
def test_refusals_leave_every_file_as_it_was(kb, moves, message):
    snapshot = read_baseline(kb).snapshot
    batch: Value = rename_batch(snapshot, **{old: new for old, new in moves.items() if old in snapshot.entries})
    if "decision/nowhere" in moves:
        batch = {
            "members": [{"address": "decision/nowhere", "move": {"id": "somewhere"}}],
            "inspection": {"targets": [{"address": "decision/nowhere", "seen": "x"}]},
        }
    before = files(kb)
    result = save_batch(kb, read_baseline(kb), batch)
    assert not result.can_save
    assert message in "\n".join(finding.text for finding in result.findings)
    assert files(kb) == before


def test_a_removed_id_is_reserved_against_a_rename(kb):
    baseline = read_baseline(kb)
    seen = fingerprint(record_data(baseline.snapshot.entries["decision/fourth"]))
    gone: Value = {
        "members": [{"address": "decision/fourth", "withdraw": {"reason": "No longer asked."}}],
        "inspection": {"targets": [{"address": "decision/fourth", "seen": seen}]},
    }
    assert save_batch(kb, baseline, gone).can_save
    result = rename(kb, **{"decision/third": "fourth"})
    assert not result.can_save
    assert "already used or reserved" in "\n".join(finding.text for finding in result.findings)


def test_an_id_move_stands_alone_and_needs_a_fresh_inspection(kb):
    baseline = read_baseline(kb)
    batch = rename_batch(baseline.snapshot, **{"decision/first": "primary"})
    members: list[Value] = [
        {"address": "decision/first", "move": {"id": "primary"}},
        {"address": "decision/fourth", "move": {"area": "work"}},
    ]
    mixed: Value = {"members": members, "inspection": batch["inspection"]}
    assert "stands alone" in "\n".join(finding.text for finding in save_batch(kb, baseline, mixed).findings)
    stale: Value = {"members": batch["members"], "inspection": {"targets": [{"address": "decision/first", "seen": "0" * 64}]}}
    assert not save_batch(kb, baseline, stale).can_save


def test_stored_history_is_only_added_to(kb):
    before = {path: path.read_bytes() for path in (kb / "history").rglob("*.yml")}
    assert rename(kb, **{"decision/first": "primary"}).can_save
    after = {path: path.read_bytes() for path in (kb / "history").rglob("*.yml")}
    assert before.items() <= after.items()
    moves = [event for event in load(kb).history.stored_events.values() if event.text("operation") == "move"]
    assert [(event.text("from"), list(event.child("before").data)) for event in moves] == [("decision/first", ["decision/primary"])]


@pytest.mark.parametrize(
    "change",
    [
        {"from": "decision/first"},
        {"from": "flow/first"},
        {"from": "decision/first#facts/x"},
        {"from": "nonsense"},
        {"after": {"decision/other": "0" * 64}},
    ],
)
def test_a_move_event_names_one_entry_unchanged_and_the_kind_it_keeps(change):
    ref = "0" * 64
    event: dict[str, Value] = {
        "operation": "move",
        "at": "2026-12-19T12:00:00+00:00",
        "where": "unknown",
        "by": "agent",
        "from": "decision/old",
        "before": {"decision/first": ref},
        "after": {"decision/first": ref},
    }
    read_event("moved", event)
    with pytest.raises(ValueError):
        read_event("moved", {**event, **change})
