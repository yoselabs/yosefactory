"""Witness: a `because` added to an entry the answer only cites (did not write) must leave the answered card closed.

Ported from the regression test of the later fix (de4360d0) to this tree's layout."""

from tests.test_v3_history_review import account, seed

from ogy.fingerprints import fingerprint
from ogy.history_events import seal_answer
from ogy.model import Value, record_data
from ogy.review_history import review_changes
from ogy.snapshot import load
from ogy.storage import read_baseline
from ogy.writer import save_batch


def reasons(root):
    return review_changes(load(root), "decision/policy")


def answered_citing_need(root):
    seed(root)
    baseline = read_baseline(root)
    seen = fingerprint(record_data(baseline.snapshot.entries["decision/policy"]))
    other: Value = {"area": "work", "options": [{"id": "keep"}]}
    batch: Value = {
        "members": [{"address": "decision/policy", "patch": {"applies_to": ["pain/need"]}}, {"address": "decision/other", "create": other}],
        "inspection": {"targets": [{"address": "decision/policy", "seen": seen}], "absent": ["decision/other"]},
    }
    result = save_batch(root, baseline, batch)
    assert result.can_save, result.findings
    baseline = read_baseline(root)
    event = account(baseline.snapshot)
    assert "pain/need" not in event["before"]  # the answer wrote nothing of the cited entry: no stored image
    # Another decision's answer did write it, so its old form is retained content.
    need = fingerprint(record_data(baseline.snapshot.entries["pain/need"]))
    earlier = account(baseline.snapshot, identity="earlier", decision="decision/other", chose="keep", include_duration=False)
    held = {"decision/other": fingerprint(record_data(baseline.snapshot.entries["decision/other"])), "pain/need": need}
    earlier = {**earlier, "before": held, "after": dict(held)}
    earlier.pop("binding", None)
    events = {"approved": event, "earlier": seal_answer("earlier", earlier)}
    result = save_batch(root, baseline, {"members": [], "inspection": {}}, events=events)
    assert result.can_save, result.findings


def rewrite_need(root, **fields):
    baseline = read_baseline(root)
    seen = fingerprint(record_data(baseline.snapshot.entries["pain/need"]))
    batch: Value = {
        "members": [{"address": "pain/need", "patch": fields}],
        "inspection": {"targets": [{"address": "pain/need", "seen": seen}]},
    }
    result = save_batch(root, baseline, batch)
    assert result.can_save, result.findings


def test_a_reason_added_to_an_entry_the_answer_only_cites_leaves_the_card_closed(tmp_path):
    root = tmp_path / "entries"
    answered_citing_need(root)
    assert reasons(root) == (), reasons(root)
    rewrite_need(root, because=["area/work"])
    assert reasons(root) == (), reasons(root)


def test_says_on_an_entry_the_answer_only_cites_reopens_the_card(tmp_path):
    root = tmp_path / "entries"
    answered_citing_need(root)
    rewrite_need(root, says="Need a different hold policy.", because=["area/work"])
    assert any("pain/need changed since" in text for text in reasons(root)), reasons(root)
