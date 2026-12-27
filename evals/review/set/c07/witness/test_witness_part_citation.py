"""A decision that cites one option of another decision is asked again when that decision changes."""

import re

import pytest
from tests.review.test_v3_receipts import persist_snapshot, shop
from tests.v3_records import command_answer

from ogy.adapters.cli import run
from ogy.entries.model import Record, Value
from ogy.review.review_cards import review_cards
from ogy.storage.snapshot import load


@pytest.fixture
def base(tmp_path):
    """`cause` is cited by `citer`, `citer` by `second`; `reader` uses the parameter `cause` sets."""
    snapshot = shop()
    del snapshot.entries["decision/policy"]
    snapshot.add(Record({"kind": "area", "id": "shop", "area": "shop", "says": "Shop."}))
    snapshot.add(Record({"kind": "pain", "id": "slow", "area": "shop", "says": "Holds run long.", "wanted": "Short holds."}))
    snapshot.entries["parameter/hold"].write("because", ["pain/slow"])
    holds: list[Value] = [{"id": key, "sets": {"parameter/hold": {"value": value}}} for key, value in (("five", 5), ("three", 3))]
    decisions: dict[str, dict[str, Value]] = {
        "cause": {"because": ["pain/slow"], "options": holds},
        "citer": {"because": ["decision/cause#options/five"], "options": [{"id": "keep"}, {"id": "drop"}]},
        "second": {"because": ["decision/citer"], "options": [{"id": "yes"}]},
        "reader": {"because": ["pain/slow"], "uses": ["parameter/hold"], "options": [{"id": "yes"}]},
    }
    for name, fields in decisions.items():
        snapshot.add(Record({"kind": "decision", "id": name, "area": "shop", "says": f"Question {name}?", **fields}))
    root = tmp_path / "entries"
    persist_snapshot(root, snapshot)
    return root


def answer(root, capsys, *choices):
    for choice in choices:
        name, option = choice.split("=")
        assert command_answer(root, f"decision/{name}", option) == 0, capsys.readouterr()


def checked(root, capsys):
    capsys.readouterr()
    assert run(["check", str(root)]) == 0
    return capsys.readouterr().out


def rows(out):
    return set(re.findall(r"^decision/(\w+)#reason-changed/decision/(\w+): to ask", out, re.MULTILINE))


def settled(out):
    return set(re.findall(r"^decision/(\w+)#effective/\S+: settled", out, re.MULTILINE))


def test_a_citation_of_an_option_of_the_decision_is_still_a_citation_of_the_decision(base, capsys):
    answer(base, capsys, "cause=five", "citer=keep", "cause=three")

    assert rows(checked(base, capsys)) == {("citer", "cause")}
