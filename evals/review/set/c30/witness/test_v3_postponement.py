"""Postponed (stored `pending`) answers change no policy; a date names when the card is asked again (ogy-ihzq, ogy-uit1k)."""

from datetime import UTC, datetime, timedelta
from functools import partial
from shutil import copytree

import any_yaml
import pytest
from tests.adapters import test_v3_capture as capture
from tests.review.test_v3_receipts import granted_shop, persist_snapshot, shop
from tests.v3_records import choose as choose_answer
from tests.v3_records import files, tomorrow
from tests.write.test_v3_answer_creation import CREATED, FRESH
from tests.write.test_v3_mutations import inspected

from ogy.adapters.cli import run
from ogy.check.checks import check
from ogy.check.work import Status, computed_work
from ogy.effective import postponement
from ogy.effective.assignments import effective_answers, pending_answers, prescriptions
from ogy.entries.forks import fork_seen
from ogy.entries.model import Record, Value, record_data
from ogy.events.history_events import read_event, seal_answer
from ogy.review.review_cards import review_cards
from ogy.review.review_history import recorded_choices, review_selection
from ogy.show import show_views
from ogy.show.find import search
from ogy.show.show_readback import readback_view
from ogy.storage.snapshot import base_path, load
from ogy.storage.storage import read_baseline
from ogy.write import answers
from ogy.write.answers import answer_batch
from ogy.write.resolve import resolve_fork
from ogy.write.writer import save_batch

captured_shop = capture.captured_shop


choose = partial(choose_answer, pending=False, review_always=False)


def pending_id(root):
    return pending_answers(load(root))[0].id


def assert_saved(result):
    assert result.can_save, result.findings
    assert result.snapshot is not None
    assert not result.snapshot.errors


@pytest.mark.parametrize("clarification", ["three", "five"])
def test_first_pending_then_unconditional_closes_immutable_account(tmp_path, clarification):
    root = tmp_path / "entries"
    snapshot = shop()
    snapshot.entries["decision/policy"].write("proposal", {"chose": "five", "why": "Keep the longer holding period."})
    persist_snapshot(root, snapshot)
    stale = review_cards(load(root), ["decision/policy"]).fingerprint
    assert_saved(choose(root, pending=True, note="Reminders must work first."))
    identity = pending_id(root)
    snapshot = load(root)
    original = record_data(snapshot.history.events[identity])
    assert original["before"] == original["after"]
    assert not effective_answers(snapshot)
    assert not prescriptions(snapshot)
    assert snapshot.entries["parameter/hold"].value("value") == 5
    listed = computed_work(snapshot, check(snapshot)).items
    assert any(item.subject == f"decision/policy#postponed/{identity}" and item.labels == (Status.POSTPONED,) for item in listed)
    assert not any("#proposal/" in item.subject for item in listed)
    rendered = review_cards(snapshot, ["decision/policy"]).render()
    for text in (identity, "Reminders must work first.", "Use the selected policy.", "on unconditional choice.", "postponed until "):
        assert text in rendered
    assert "[postponed until " in readback_view(snapshot)
    assert "postponed" in search(snapshot, (identity,))[0].detail
    before = files(root)
    result = choose(root, clarification, seen=stale)
    assert not result.can_save
    assert any(f.check == "R2" for f in result.findings)
    assert files(root) == before
    assert_saved(choose(root, clarification))
    snapshot = load(root)
    assert not pending_answers(snapshot)
    assert len(effective_answers(snapshot)) == 1
    assert snapshot.entries["parameter/hold"].value("value") == (3 if clarification == "three" else 5)
    assert record_data(snapshot.history.events[identity]) == original
    assert not any("#postponed/" in item.subject for item in computed_work(snapshot, check(snapshot)).items)
    closed = next(
        Record(item) for item in recorded_choices(snapshot, ("decision/policy",)) if isinstance(item, dict) and item.get("id") == identity
    )
    assert closed.text("status") == "superseded"
    assert closed.text("condition") == "pending"
    assert "not effective" in search(snapshot, (identity,))[0].detail
    assert "[not effective]" in readback_view(snapshot)
    assert "(superseded)" in readback_view(snapshot)
    assert "Reminders must work first." in readback_view(snapshot)


def test_five_pending_three_three_five_never_resurrects_closed_pending(tmp_path):
    root = tmp_path / "entries"
    persist_snapshot(root, shop())
    retained = {}
    for option, pending, value in (("five", False, 5), ("three", True, 5), ("three", False, 3), ("five", False, 5)):
        assert_saved(choose(root, option, pending=pending))
        snapshot = load(root)
        assert snapshot.entries["parameter/hold"].value("value") == value
        for key, event in retained.items():
            assert record_data(snapshot.history.events[key]) == event
        retained = {key: record_data(event) for key, event in snapshot.history.events.items()}
        assert bool(pending_answers(snapshot)) == pending
    assert not any("#postponed/" in item.subject for item in computed_work(snapshot, check(snapshot)).items)


def test_a_delegated_same_option_answer_is_refused(tmp_path):
    root = tmp_path / "entries"
    persist_snapshot(root, shop())
    assert_saved(choose(root, "five"))
    before = files(root)
    result = choose(root, "five", by="agent", delegated="decision/policy")
    assert not result.can_save
    assert any("cannot replace a person's answer" in f.text for f in result.findings)  # R3 refuses it before any confirmation
    assert files(root) == before


def test_owner_confirmation_closes_a_postponement(tmp_path):
    root = tmp_path / "entries"
    persist_snapshot(root, shop())
    assert_saved(choose(root, "five"))
    assert_saved(choose(root, pending=True))
    assert_saved(choose(root, "five"))
    assert [a.decision for a in effective_answers(load(root))] == ["decision/policy"]
    assert not pending_answers(load(root))


@pytest.mark.parametrize("pending", [False, True])
def test_displayed_no_effect_rejection_and_note_alone(tmp_path, pending):
    root = tmp_path / "entries"
    snapshot = shop()
    snapshot.entries["decision/policy"].write("options", [{"id": "three", "sets": {"parameter/hold": {"value": 3}}}, {"id": "no"}])
    persist_snapshot(root, snapshot)
    if pending:
        assert_saved(choose(root, pending=True))
    assert_saved(choose(root, "no", note="The owner hesitated."))
    snapshot = load(root)
    assert snapshot.entries["parameter/hold"].value("value") == 5
    assert not pending_answers(snapshot)
    assert effective_answers(snapshot)[0].option.text("id") == "no"
    assert "The owner hesitated." in readback_view(snapshot)


@pytest.mark.parametrize("effect", ["create", "field-null", "target-null"])
def test_pending_effects_neither_apply_nor_reserve_until_activation(tmp_path, effect):
    root = tmp_path / "entries"
    snapshot = shop()
    target = FRESH if effect == "create" else "parameter/hold"
    patch = CREATED if effect == "create" else {"unit": None} if effect == "field-null" else None
    snapshot.entries["decision/policy"].write("options", [{"id": "choose", "sets": {target: patch}}])
    persist_snapshot(root, snapshot)
    literal = {key: record_data(entry) for key, entry in load(root).entries.items()}
    assert_saved(choose(root, "choose", pending=True))
    snapshot = load(root)
    assert {key: record_data(entry) for key, entry in snapshot.entries.items()} == literal
    assert not snapshot.reserved_ids
    assert not snapshot.reserved_parts
    event = snapshot.history.events[pending_id(root)]
    assert event.value("before") == event.value("after")
    if effect == "create":
        assert event.child("before").value(target) is None
        assert event.child("receipt").child("targets").value(target) is None
    assert_saved(choose(root, "choose"))
    snapshot = load(root)
    assert not pending_answers(snapshot)
    if effect == "create":
        assert target in snapshot.entries
    elif effect == "field-null":
        assert not snapshot.entries[target].has("unit")
    else:
        assert target not in snapshot.entries
        assert "hold" in snapshot.reserved_ids


def test_independent_inspected_put_stales_old_review_and_survives_fresh_clarification(tmp_path):
    root = tmp_path / "entries"
    persist_snapshot(root, shop())
    assert_saved(choose(root, "five"))
    assert_saved(choose(root, pending=True))
    stale = review_cards(load(root), ["decision/policy"]).fingerprint
    baseline = read_baseline(root)
    assert_saved(save_batch(root, baseline, inspected(baseline.snapshot, "parameter/hold", "patch", {"says": "Independent description."})))
    before = files(root)
    result = choose(root, seen=stale)
    assert not result.can_save
    assert any(f.check == "R2" for f in result.findings)
    assert files(root) == before
    assert_saved(choose(root))
    assert load(root).entries["parameter/hold"].text("says") == "Independent description."


@pytest.mark.parametrize("invalid", [False, True])
def test_mixed_effective_and_pending_batch_is_atomic(tmp_path, invalid):
    root = tmp_path / "entries"
    snapshot = shop()
    snapshot.add(Record({"kind": "decision", "id": "other", "area": "shop", "options": [{"id": "keep"}]}))
    persist_snapshot(root, snapshot)
    display = review_cards(load(root), ["decision/policy", "decision/other"])
    before = files(root)
    result = answer_batch(
        root,
        [
            {"decision": "decision/policy", "option": "three", "until": tomorrow()},
            {"decision": "decision/other", "option": "missing" if invalid else "keep"},
        ],
        display.fingerprint,
        said="Use both choices.",
        by="owner",
    )
    if invalid:
        assert not result.can_save
        assert files(root) == before
    else:
        assert_saved(result)
        snapshot = load(root)
        assert len(effective_answers(snapshot)) == len(pending_answers(snapshot)) == 1
        assert snapshot.entries["parameter/hold"].value("value") == 5


@pytest.mark.parametrize("option", ["three", None])
@pytest.mark.parametrize("authority", ["grant", "absent", "owner"])
def test_pending_agent_uses_existing_authority(tmp_path, authority, option):
    root = tmp_path / "entries"
    persist_snapshot(root, granted_shop() if authority != "absent" else shop())
    if authority == "owner":
        assert_saved(choose(root, "five"))
    before = files(root)
    result = choose(root, option, pending=True, by="agent", delegated="permission" if authority != "absent" else None)
    if authority == "grant":
        assert_saved(result)
        assert load(root).history.events[pending_id(root)].text("delegated") == "permission"
    else:
        assert not result.can_save
        assert files(root) == before


@pytest.mark.parametrize("envelope", [False, True])
def test_pending_only_save_preserves_every_non_history_byte(tmp_path, envelope):
    root = tmp_path / "entries"
    persist_snapshot(root, shop())
    path = root / "parameter/hold.yml"
    path.write_text("# Keep this comment and order.\nunit: days\nvalue: 5\narea: shop\nid: hold\nkind: parameter\n")
    if envelope:
        base_path(root).write_text("# Keep the envelope.\nconstitution: area/constitution\nformat: ogy-v3\n")
    before = files(tmp_path)
    assert_saved(choose(root, pending=True))
    after = {key: data for key, data in files(tmp_path).items() if "/history/" not in key}
    assert after == before


@pytest.mark.parametrize("tamper", ["missing", "extra", "misdirected", "fields"])
def test_clarification_requires_exact_disclosed_edge_set(tmp_path, monkeypatch, tamper):
    root = tmp_path / "entries"
    persist_snapshot(root, shop())
    assert_saved(choose(root, pending=True))
    original = answers.answer_data

    def altered(*args, **kwargs):
        data, retained = original(*args, **kwargs)
        edges = data["supersedes"]
        assert isinstance(edges, list) and edges
        if tamper == "missing":
            data["supersedes"] = []
        elif tamper == "extra":
            data["supersedes"] = [*edges, edges[0]]
        else:
            assert isinstance(edges[0], dict)
            edges[0]["target" if tamper == "misdirected" else "fields"] = "parameter/hold" if tamper == "misdirected" else []
        return data, retained

    monkeypatch.setattr(answers, "answer_data", altered)
    before = files(root)
    result = choose(root)
    assert not result.can_save
    assert files(root) == before


def test_cli_pending_note_and_file_exclusion(tmp_path, capsys):
    root = tmp_path / "entries"
    persist_snapshot(root, shop())
    seen = review_cards(load(root), ["decision/policy"]).fingerprint
    args = ["answer", str(root), "--seen", seen, "--said", "Three days if reminders work.", "--by", "owner"]
    for flag in (["--until", tomorrow()], ["--note", "Hesitant."]):
        before = files(root)
        assert run([*args, "--file", str(tmp_path / "unused.yml"), *flag]) == 2
        assert files(root) == before
    assert run([*args, "decision/policy", "three", "--until", tomorrow(), "--note", "Reminders first."]) == 0
    snapshot = load(root)
    assert snapshot.entries["parameter/hold"].value("value") == 5
    assert "Reminders first." in readback_view(snapshot)
    assert "answers saved atomically" in capsys.readouterr().out


@pytest.mark.parametrize("members", [{"condition": "maybe"}, {"condition": None}, {"note": " "}, {"note": 3}])
def test_condition_and_note_are_explicit_validated_members(tmp_path, members):
    root = tmp_path / "entries"
    persist_snapshot(root, shop())
    before = files(root)
    result = answer_batch(
        root,
        [{"decision": "decision/policy", "option": "three", **members}],
        review_cards(load(root), ["decision/policy"]).fingerprint,
        said="Choose three.",
        by="owner",
    )
    assert not result.can_save
    assert files(root) == before


def test_independent_pending_accounts_survive_another_decision_clarification(tmp_path):
    root = tmp_path / "entries"
    snapshot = shop()
    snapshot.add(Record({"kind": "decision", "id": "other", "area": "shop", "options": [{"id": "keep"}]}))
    persist_snapshot(root, snapshot)
    assert_saved(choose(root, pending=True))
    first = pending_id(root)
    assert_saved(choose(root, "keep", pending=True, decision="decision/other"))
    other = next(a.id for a in pending_answers(load(root)) if a.decision == "decision/other")
    assert_saved(choose(root))
    snapshot = load(root)
    assert {a.id for a in pending_answers(snapshot)} == {other}
    waiting = {item.subject for item in computed_work(snapshot, check(snapshot)).items if Status.POSTPONED in item.labels}
    assert f"decision/other#postponed/{other}" in waiting
    assert f"decision/policy#postponed/{first}" not in waiting
    assert "not effective" in search(snapshot, (first,))[0].detail
    assert "postponed" in search(snapshot, (other,))[0].detail


def test_pending_fill_can_wait_but_effective_choice_requires_resolution(tmp_path):
    root = tmp_path / "entries"
    snapshot = shop()
    snapshot.entries["decision/policy"].write("options", [{"id": "three", "sets": {"parameter/hold": {"value": {"fill": "duration"}}}}])
    persist_snapshot(root, snapshot)
    assert_saved(choose(root, pending=True))
    before = files(root)
    result = choose(root)
    assert not result.can_save
    assert any("fully resolved" in finding.text for finding in result.findings)
    assert files(root) == before
    fills: dict[str, Value] = {"duration": 3}
    display = review_cards(load(root), ["decision/policy"], fills={"decision/policy": fills})
    assert_saved(
        answer_batch(
            root,
            [{"decision": "decision/policy", "option": "three", "fills": fills}],
            display.fingerprint,
            said="Use three days unconditionally.",
            by="owner",
        )
    )
    assert load(root).entries["parameter/hold"].value("value") == 3
    assert not pending_answers(load(root))


def test_fresh_shop_cli_conditional_answer_and_unconditional_clarification(captured_shop):
    root, command = captured_shop
    for option, pending, value in (("long", False, 5), ("short", True, 5), ("short", False, 3), ("long", False, 5)):
        seen = capture.displayed_fingerprint(command("review", str(root), "--cards", "decision/hold-policy"))
        flags = ["--until", tomorrow(), "--note", "Reminders must work first."] if pending else []
        command(
            "answer",
            str(root),
            "decision/hold-policy",
            option,
            "--seen",
            seen,
            "--by",
            "owner",
            "--said",
            "Use this holding period subject to the displayed condition.",
            *flags,
        )
        assert f"value: {value}" in command("show", "parameter/hold", str(root))
    readback = command("show", "--view", "readback", str(root))
    assert "Recorded today: 4 answers, 1 with a note" in readback
    assert "postponed until " in readback and " (superseded)" in readback
    assert "Reminders must work first." in readback
    assert "#postponed/" not in command("check", str(root))


NOW = datetime(2030, 3, 4, 12, 0, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch):
    """Set the one clock; call with a number of days after NOW."""

    def at(days: float = 0) -> None:
        monkeypatch.setattr(postponement, "now", lambda: NOW + timedelta(days=days))

    at()
    return at


@pytest.fixture
def root(tmp_path, clock):
    directory = tmp_path / "entries"
    snapshot = shop()
    snapshot.entries["decision/policy"].write("proposal", {"chose": "five", "why": "Keep the longer holding period."})
    persist_snapshot(directory, snapshot)
    return directory


def give(root, option="three", **member):
    meaning = review_cards(load(root), ["decision/policy"]).fingerprint
    choice = {"decision": "decision/policy", **({} if option is None else {"option": option}), **member}
    return answer_batch(root, [choice], meaning, said="Later.", by="owner", name="Ada")


def rows(root):
    snapshot = load(root)
    return [item for item in computed_work(snapshot, check(snapshot)).items if item.subject.startswith("decision/policy#")]


def test_until_its_date_a_postponed_card_is_only_listed_and_then_asked_again(root, clock, capsys):
    assert give(root, until="2030-03-06").can_save
    (item,) = rows(root)
    assert item.labels == (Status.POSTPONED,)
    assert item.note == "until 2030-03-06T00:00:00+00:00"
    assert "| agreed by: Ada (postponed until 2030-03-06T00:00:00+00:00)" in item.line(load(root))
    assert "decision/policy" not in review_selection(load(root))
    capsys.readouterr()
    assert run(["check", str(root)]) == 0
    assert "postponed: 1" in capsys.readouterr().out
    clock(1.5)  # 2030-03-06T00:00Z
    (item,) = rows(root)
    assert item.labels == (Status.TO_ASK,)
    assert "2030-03-06T00:00:00+00:00, which has come" in item.note
    assert "decision/policy" in review_selection(load(root))
    assert run(["review", str(root)]) == 0
    assert "Card: decision/policy" in capsys.readouterr().out


def test_a_card_postponed_again_keeps_both_postponements_in_history(root, clock):
    assert give(root, until="2030-03-05").can_save
    clock(1)
    assert give(root, until="2030-03-06T09:30").can_save
    snapshot = load(root)
    assert not snapshot.errors
    (waiting,) = pending_answers(snapshot)
    choices = [choice for choice in recorded_choices(snapshot, ("decision/policy",)) if isinstance(choice, dict)]
    assert sorted((str(choice["until"]), str(choice["status"])) for choice in choices) == [
        ("2030-03-05T00:00:00+00:00", "superseded"),
        ("2030-03-06T09:30:00+00:00", "pending"),
    ]
    assert [item.subject for item in rows(root)] == [f"decision/policy#postponed/{waiting.id}"]


@pytest.mark.parametrize(
    "until,reason",
    [
        ("", "not a date or time"),
        (None, "not a date or time"),
        ("next week", "not a date or time"),
        ("2030-03-04", "is not after now"),
        ("2030-03-04T12:00:00+00:00", "is not after now"),
        ("2030-03-06T12:00:01Z", "more than two days after now"),
        ("2030-03-07", "more than two days after now"),
        ("20300305", "not a date or time"),
        ("2030-W10-2", "not a date or time"),
        ("2030-03-05T24:00", "not a date or time"),
        ("2030-02-30", "not a date or time"),
    ],
)
def test_a_postponement_without_an_acceptable_date_is_refused_with_the_reason(root, until, reason):
    before = files(root)
    result = give(root, until=until)
    assert not result.can_save
    (finding,) = result.findings
    assert reason in finding.text
    assert "at most two days ahead" in finding.text
    assert files(root) == before


@pytest.mark.parametrize(
    "until,stored",
    [
        ("2030-03-06T12:00:00+00:00", "2030-03-06T12:00:00+00:00"),
        ("2030-03-05", "2030-03-05T00:00:00+00:00"),
        ("2030-03-05 08:00", "2030-03-05T08:00:00+00:00"),
        ("2030-03-05T08:00+02:00", "2030-03-05T08:00:00+02:00"),
    ],
)
def test_a_date_or_a_time_without_a_zone_means_utc(root, until, stored):
    assert give(root, until=until).can_save
    (item,) = postponement.postponements(load(root))
    assert item.until == stored


def test_a_conditional_answer_without_a_date_is_refused_and_says_how_to_postpone(root):
    result = give(root, condition="pending")
    assert not result.can_save
    assert "give `until`" in result.findings[0].text


def test_an_empty_date_on_the_command_line_is_refused_with_the_reason(root, capsys):
    meaning = review_cards(load(root), ["decision/policy"]).fingerprint
    capsys.readouterr()
    assert run(["answer", str(root), "decision/policy", "three", "--until", "", "--seen", meaning, "--said", "x", "--by", "owner"]) == 3
    assert "name a date or time" in capsys.readouterr().err


def test_an_answered_card_postponed_with_the_option_in_force_is_quiet_until_its_date(root, clock):
    assert give(root, "five").can_save
    path = root / "decision/policy.yml"
    any_yaml.replace(path, {**record_data(load(root).entries["decision/policy"]), "says": "Which holding period now?"})
    assert "decision/policy" in review_selection(load(root))
    assert give(root, "five", until="2030-03-06").can_save
    assert [answer.option.text("id") for answer in effective_answers(load(root))] == ["five"]
    assert "decision/policy" not in review_selection(load(root))
    assert not [item for item in rows(root) if Status.TO_ASK in item.labels]
    clock(2)
    assert "decision/policy" in review_selection(load(root))


def test_check_of_a_base_without_postponed_cards_does_not_depend_on_the_day(root, clock, capsys):
    capsys.readouterr()
    outputs = []
    for days in (0, 4000):
        clock(days)
        assert run(["check", str(root)]) == 0
        outputs.append(capsys.readouterr().out)
    assert outputs[0] == outputs[1]


def test_an_unquoted_date_in_a_batch_file_is_refused_and_says_to_quote_it(root, capsys):
    batch = root.parent / "choices.yml"
    batch.write_text("- decision: decision/policy\n  option: three\n  until: 2030-03-05\n", encoding="utf-8")
    meaning = review_cards(load(root), ["decision/policy"]).fingerprint
    capsys.readouterr()
    assert run(["answer", str(root), "--file", str(batch), "--seen", meaning, "--said", "x", "--by", "owner"]) == 3
    assert "quote the date in --file" in capsys.readouterr().err


def command_date_only(root, *more, until="2030-03-05"):
    seen = review_cards(load(root), ["decision/policy"]).fingerprint
    args = ["answer", str(root), "decision/policy", "--until", until, "--seen", seen, "--said", "Ask me later.", "--by", "owner"]
    return run([*args, "--name", "Ada", *more])


def printed(capsys, *args):
    capsys.readouterr()
    assert run(list(args)) == 0, capsys.readouterr()
    return capsys.readouterr().out


def test_a_date_alone_postpones_and_no_view_names_a_leaning(root, clock, capsys):
    """ogy-pyahk: listed until the date, then asked again; every view says postponed and names no option."""
    before = load(root)
    assert command_date_only(root) == 0
    snapshot = load(root)
    assert not snapshot.errors
    ((identity, event),) = snapshot.history.events.items()
    assert event.value("choice") == {"decision": "decision/policy"}
    until = "postponed until 2030-03-05T00:00:00+00:00"
    (item,) = rows(root)
    assert item.labels == (Status.POSTPONED,)
    assert f"| agreed by: Ada ({until})" in item.line(snapshot)
    card = review_cards(snapshot, ["decision/policy"]).render()
    assert f"{identity}: no option named" in card
    assert "Unavailable" not in card
    assert f"Ada: decision/policy [{until}]" in readback_view(snapshot, today=datetime.now(UTC).date())
    (hit,) = search(snapshot, (identity,))
    assert hit.detail.startswith(f"({until}, ")
    (recorded,) = recorded_choices(snapshot, ("decision/policy",))
    assert isinstance(recorded, dict) and "option" not in recorded
    assert f"{identity}: decision/policy [{until}]" in show_views.diff_view(before, snapshot)
    impact = printed(capsys, "show", "decision/policy", str(root), "--view", "impact")
    assert "Postponed: no option was named; nothing applies yet." in impact
    context = printed(capsys, "show", "--view", "context", str(root))
    assert f"{until}:" not in context
    assert "decision/policy" not in review_selection(load(root))
    clock(1)
    (item,) = rows(root)
    assert item.labels == (Status.TO_ASK,)
    assert "decision/policy" in review_selection(load(root))


@pytest.mark.parametrize("then", ["five", None])
@pytest.mark.parametrize("first", ["three", None])
def test_a_card_is_postponed_again_with_or_without_a_leaning_and_a_later_answer_closes_it(root, clock, first, then):
    assert give(root, first, until="2030-03-05").can_save
    clock(1)
    assert_saved(give(root, then, until="2030-03-06"))
    (waiting,) = postponement.postponements(load(root))
    assert (waiting.option, waiting.until) == (then or "", "2030-03-06T00:00:00+00:00")
    assert_saved(give(root, "three"))
    snapshot = load(root)
    assert not snapshot.errors and not snapshot.forks
    assert not pending_answers(snapshot)
    assert snapshot.entries["parameter/hold"].value("value") == 3
    assert len(recorded_choices(snapshot, ("decision/policy",))) == 3
    assert "(superseded)" in readback_view(snapshot, today=datetime.now(UTC).date())
    assert review_cards(snapshot, ["decision/policy"]).render()


def test_a_date_alone_postpones_an_answered_card_and_leaves_its_answer_in_force(root):
    entry = load(root).entries["decision/policy"]
    path = root / "decision/policy.yml"
    any_yaml.replace(path, {**record_data(entry), "options": [{"id": "three", "sets": {"parameter/hold": {"value": 3}}}, {"id": "five"}]})
    assert_saved(give(root, "three"))
    assert_saved(give(root, None, until="2030-03-05"))
    snapshot = load(root)
    assert not snapshot.errors
    assert [answer.option.text("id") for answer in effective_answers(snapshot)] == ["three"]
    assert [item.option for item in postponement.postponements(snapshot)] == [""]
    assert_saved(give(root, "three"))
    assert not pending_answers(load(root))


@pytest.mark.parametrize(
    "members,reason",
    [
        ({}, "only `until` may omit the option"),
        ({"option": "", "until": "2030-03-05"}, "only `until` may omit the option"),
        ({"until": "2030-03-05", "fills": {"duration": 3}}, "fills belong to an option"),
    ],
)
def test_the_option_is_left_out_only_to_postpone(root, members, reason):
    before = files(root)
    result = give(root, members.get("option"), **{key: value for key, value in members.items() if key != "option"})
    assert not result.can_save
    assert reason in result.findings[0].text
    assert files(root) == before


@pytest.mark.parametrize("flags,code", [([], 2), (["--fills", '{"duration": 3}', "--until", "2030-03-05"], 3)])
def test_the_command_line_asks_for_an_option_unless_postponing(root, flags, code):
    seen = review_cards(load(root), ["decision/policy"]).fingerprint
    before = files(root)
    assert run(["answer", str(root), "decision/policy", "--seen", seen, "--said", "x", "--by", "owner", *flags]) == code
    assert files(root) == before


def test_a_file_of_answers_may_name_only_a_date(root):
    batch = root.parent / "choices.yml"
    batch.write_text("- decision: decision/policy\n  until: '2030-03-05'\n", encoding="utf-8")
    seen = review_cards(load(root), ["decision/policy"]).fingerprint
    assert run(["answer", str(root), "--file", str(batch), "--seen", seen, "--said", "Later.", "--by", "owner"]) == 0
    assert [item.option for item in postponement.postponements(load(root))] == [""]


@pytest.mark.parametrize(
    "condition,until,accepted",
    [("pending", True, True), ("pending", False, False), ("effective", False, False), ("effective", True, False)],
)
def test_a_stored_answer_names_no_option_only_when_it_is_postponed(root, condition, until, accepted):
    assert_saved(give(root, None, until="2030-03-05"))
    ((identity, event),) = load(root).history.events.items()
    data = {**record_data(event), "condition": condition}
    if not until:
        data.pop("until")
    data = seal_answer(identity, data)
    if accepted:
        assert read_event(identity, data)
    else:
        with pytest.raises(ValueError, match="may name no option"):
            read_event(identity, data)


def test_a_postponement_stored_before_dates_still_reads(root):
    assert_saved(give(root, "three", until="2030-03-05"))
    ((identity, event),) = load(root).history.events.items()
    data = {key: value for key, value in record_data(event).items() if key != "until"}
    assert read_event(identity, seal_answer(identity, data))


@pytest.mark.parametrize(
    "mine,theirs",
    [
        ((None, "2030-03-05"), (None, "2030-03-06")),
        ((None, "2030-03-05"), ("three", "2030-03-06")),
        # `five` is the value already held: resolve cannot take back a changed one, with a leaning or without.
        ((None, "2030-03-05"), ("five", None)),
    ],
    ids=["two-dates", "date-and-leaning", "date-and-answer"],
)
@pytest.mark.parametrize("kept", [0, 1])
def test_a_date_given_apart_from_another_word_is_a_clash_that_resolve_settles(root, mine, theirs, kept):
    session = root.parent / "session" / root.name
    copytree(root, session)
    for side, (option, until) in ((root, mine), (session, theirs)):
        assert_saved(give(side, option, **({"until": until} if until else {})))
    copytree(session / "history", root / "history", dirs_exist_ok=True)
    snapshot = load(root)
    assert not snapshot.errors, snapshot.errors
    keys = snapshot.forks["decision/policy"]
    assert len(keys) == 2
    seen = fork_seen("decision/policy", keys)
    assert_saved(resolve_fork(root, "decision/policy", keys[kept], seen, said="That one.", where="test", by="owner"))
    after = load(root)
    assert not after.errors and not after.forks
    assert after.history.set_aside == {keys[1 - kept]}
    assert review_cards(after, ["decision/policy"]).render()
    assert readback_view(after, today=datetime.now(UTC).date())
