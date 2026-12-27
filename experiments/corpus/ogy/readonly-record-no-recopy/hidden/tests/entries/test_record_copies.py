"""A read-only record copies once on the way in and once per container it hands out; its children share its own store (ogy-gdoa6)."""

from __future__ import annotations

import pytest

from ogy.entries import records
from ogy.entries.records import Record, record_data


@pytest.fixture
def copies(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    seen: list[object] = []
    original = records.deepcopy

    def counted(value: object) -> object:
        seen.append(value)
        return original(value)

    monkeypatch.setattr(records, "deepcopy", counted)
    return seen


def sample() -> Record:
    data = {"id": "x", "flag": True, "inner": {"a": "b", "deep": {"n": 1}}, "rows": [{"k": "v"}, {"k": "w"}]}
    return Record(data, readonly=True)


def test_reading_scalars_and_children_copies_nothing(copies: list[object]) -> None:
    record = sample()
    copies.clear()
    assert record.text("id") == "x"
    assert record.flag("flag")
    assert record.child("inner").child("deep").value("n") == 1
    assert [row.text("k") for row in record.records("rows")] == ["v", "w"]
    assert copies == []


def test_handing_a_container_out_copies_it_once(copies: list[object]) -> None:
    record = sample()
    copies.clear()
    record.value("inner")
    assert len(copies) == 1


def test_a_child_cannot_change_its_parent() -> None:
    record = sample()
    handed = record.child("inner").data
    handed["a"] = "changed"
    record_data(record.child("inner"))["a"] = "changed"
    record.value("inner")["a"] = "changed"  # type: ignore[index]
    assert record.child("inner").text("a") == "b"
    with pytest.raises(TypeError):
        record.child("inner").write("a", "changed")
