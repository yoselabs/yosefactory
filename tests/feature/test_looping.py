from __future__ import annotations

from unittest.mock import create_autospec

from any_tracker import Dispatch, Held

from yosefactory.feature.building.looping import Subtasks


def test_ready_subtasks_are_taken_although_the_ready_listing_carries_no_parent() -> None:
    dispatch = create_autospec(Dispatch, instance=True)
    dispatch.ready.return_value = [
        Held("bd-1", "F-1", "f", closed=False, touched=False, version="v"),
        Held("bd-2", "F-1/T1", "f", closed=False, touched=False, version="v"),
    ]
    ready = Subtasks(dispatch, "F-1").ready("subtask:F-1")
    assert [held.key for held in ready] == ["F-1/T1"]
