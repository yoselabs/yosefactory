"""Concurrent observations and independent edits merge without a fork (ogy-8pdmr, ogy-nkhbg)."""

from random import Random
from shutil import copytree

import any_yaml
import pytest
from tests.events.test_v3_base_evidence import seed
from tests.events.test_v3_forks import merged_fork
from tests.write.test_v3_switches import choose
from tests.write.test_v3_switches_chain import patch
from tests.write.test_v3_switches_oracle import TARGET, ask

from ogy.check.checks import check
from ogy.effective.assignments import effective_answers
from ogy.entries.model import record_data
from ogy.entries.rules import Rule
from ogy.review.review_output import show_review
from ogy.storage.snapshot import load


def merge(root, session):
    copytree(session / "history", root / "history", dirs_exist_ok=True)
    return load(root)


def test_pending_observation_beside_an_independent_put_merges_readable(tmp_path):
    root, session = tmp_path / "entries", tmp_path / "session" / "entries"
    seed(root, {})
    copytree(root, session)
    assert ask(session, "apply", pending=True).can_save
    patch(root, TARGET, {"avoid": ["beast"]})
    snapshot = merge(root, session)
    assert not snapshot.errors, snapshot.errors
    assert choose(root, "apply").can_save
    assert not load(root).errors


def test_pending_observation_beside_an_activation_merges_readable(tmp_path):
    root, session = tmp_path / "entries", tmp_path / "session" / "entries"
    seed(root, {})
    copytree(root, session)
    assert ask(session, "apply", pending=True).can_save
    assert choose(root, "apply").can_save
    snapshot = merge(root, session)
    assert not snapshot.errors, snapshot.errors
    # Two answers to one unanswered decision are a real fork; the target they both set is not.
    assert set(snapshot.forks) <= {"decision/policy"}


def test_confirmation_beside_an_edit_of_the_target_does_not_fork(tmp_path):
    root, session = tmp_path / "entries", tmp_path / "session" / "entries"
    seed(root, {})
    patch(root, TARGET, {"avoid": ["first"]})
    assert choose(root, "apply").can_save
    copytree(root, session)
    assert choose(session, "apply").can_save
    patch(root, TARGET, {"avoid": ["second"]})
    snapshot = merge(root, session)
    assert not snapshot.errors, snapshot.errors
    assert not snapshot.forks
    assert snapshot.entries[TARGET].value("avoid") == ["second"]
    confirmations = [event for event in snapshot.history.events.values() if event.text("operation") == "answer"]
    assert len(confirmations) == 2
    assert choose(root, "omit").can_save
    assert not load(root).forks


def test_pending_observation_beside_an_edit_of_the_target_does_not_fork(tmp_path):
    root, session = tmp_path / "entries", tmp_path / "session" / "entries"
    seed(root, {})
    patch(root, TARGET, {"avoid": ["first"]})
    assert choose(root, "apply").can_save
    copytree(root, session)
    assert ask(session, "omit", pending=True).can_save
    patch(root, TARGET, {"avoid": ["second"]})
    snapshot = merge(root, session)
    assert not snapshot.errors, snapshot.errors
    assert not snapshot.forks


def test_a_fork_beside_a_hard_history_error_keeps_no_forks(tmp_path):
    root = merged_fork(tmp_path, "successors")
    key, event = next((key, event) for key, event in load(root).history.events.items() if event.records("follows"))
    data = record_data(event)
    data.pop("base")
    data.pop("follows")
    any_yaml.replace(root / f"history/events/{key}.yml", data)
    snapshot = load(root)
    assert any("missing its base" in error.text for error in snapshot.errors)
    assert not snapshot.forks
    assert "fork" not in str(show_review(snapshot, TARGET))


DECISION = "decision/policy"
OPTIONS = ("apply", "omit", "third")


def answered_apart(tmp_path, alice, bob, *, sets, prior=()):
    """Two sessions answer one decision from a shared base, neither seeing the other; then their histories meet."""
    root, session = tmp_path / "entries", tmp_path / "session" / "entries"
    seed(root, {}, {"avoid": ["beast"]})
    effect = {"sets": {TARGET: {"avoid": ["beast"]}}} if sets else {}
    patch(root, DECISION, {"options": [{"id": "apply", **effect}, {"id": "omit"}, {"id": "third"}]})
    for option in prior:
        assert choose(root, option).can_save
    copytree(root, session)
    for side, options in ((root, alice), (session, bob)):
        for option in options:
            result = choose(side, option)
            assert result.can_save, result.findings
    return merge(root, session)


def assert_fork_reported(snapshot):
    assert not snapshot.errors, snapshot.errors
    assert DECISION in snapshot.forks
    assert any(found.variant == Rule.HISTORY_FORK and found.subject == DECISION for found in check(snapshot))
    assert not [answer for answer in effective_answers(snapshot) if answer.decision == DECISION]


@pytest.mark.parametrize("sets", [False, True], ids=["sets-nothing", "sets-a-value"])
@pytest.mark.parametrize(
    ("alice", "bob", "prior"),
    [
        pytest.param(("apply", "omit"), ("apply",), (), id="another-option"),
        pytest.param(("apply", "omit"), ("third",), (), id="bob-takes-a-third-option"),
        pytest.param(("apply", "omit", "apply"), ("omit",), (), id="back-to-the-first"),
        pytest.param(("apply", "apply"), ("omit",), (), id="same-option-again"),
        pytest.param(("apply", "omit", "third"), ("apply",), (), id="three-answers"),
        pytest.param(("apply", "omit"), ("omit", "apply"), (), id="both-answered-again"),
        pytest.param(("omit",), ("third",), ("apply",), id="one-each-after-a-shared-answer"),
        pytest.param(("omit", "apply"), ("third",), ("apply",), id="again-after-a-shared-answer"),
    ],
)
def test_answers_given_apart_are_a_fork(tmp_path, alice, bob, prior, sets):
    assert_fork_reported(answered_apart(tmp_path, alice, bob, sets=sets, prior=prior))


@pytest.mark.parametrize("seed_number", range(12))
def test_any_two_runs_of_answers_given_apart_are_reported(tmp_path, seed_number):
    draw = Random(seed_number)  # noqa: S311 -- a seeded draw of test cases, not a secret
    prior, alice, bob = (tuple(draw.choices(OPTIONS, k=draw.randint(low, high))) for low, high in ((0, 2), (1, 3), (1, 3)))
    snapshot = answered_apart(tmp_path, alice, bob, sets=draw.random() < 0.5, prior=prior)
    assert_fork_reported(snapshot)  # refusing the whole history would not count: it names no card to pick


def test_confirmation_beside_an_edit_of_its_decision_does_not_fork(tmp_path):
    root, session = tmp_path / "entries", tmp_path / "session" / "entries"
    seed(root, {})
    for _ in range(2):  # the second answer gives the decision a base for the confirmation and the edit to follow
        assert choose(root, "apply").can_save
    assert any(DECISION in event.child("base").data for event in load(root).history.events.values())
    copytree(root, session)
    assert choose(session, "apply").can_save
    patch(root, DECISION, {"says": "Which policy applies?"})
    snapshot = merge(root, session)
    assert not snapshot.errors, snapshot.errors
    assert not snapshot.forks
