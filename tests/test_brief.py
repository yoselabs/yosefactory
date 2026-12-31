"""The handoff between steps: the note a step leaves, and what the next step's prompt takes from it."""

from __future__ import annotations

from yosefactory.brief import HEADING, ask, handoff


def test_the_note_is_what_the_next_step_gets_when_one_was_left() -> None:
    text = "I read forty files.\n" * 50 + f"{HEADING}\ngoal: fix the parser\nchange: src/p.py:parse stop at the first closer"
    section = handoff("investigate", text, 4000)
    assert section.startswith("## Handoff from investigate\ngoal: fix the parser")
    assert "forty files" not in section


def test_an_open_item_in_a_note_is_sent_back_to_the_task() -> None:
    assert "settle it from the task text" in handoff("plan", f"{HEADING}\nopen: how large may feedback be", 4000)


def test_the_last_note_wins_when_the_answer_quotes_an_earlier_one() -> None:
    text = f"{HEADING}\ngoal: old\n\nmore work\n\n{HEADING}\ngoal: new"
    assert "goal: new" in handoff("plan", text, 4000)
    assert "goal: old" not in handoff("plan", text, 4000)


def test_an_answer_without_a_note_is_passed_as_before() -> None:
    assert handoff("implement", "the diff", 4000) == "## Output of implement\nthe diff"


def test_an_empty_note_falls_back_to_the_answer() -> None:
    assert handoff("implement", f"did it\n{HEADING}\n", 4000).startswith("## Output of implement\n")


def test_a_cut_answer_says_how_much_was_cut() -> None:
    section = handoff("implement", "HEAD " + "x" * 5000, 4000)
    assert "(cut: the last 4000 of 5005 characters)" in section
    assert "HEAD" not in section


def test_the_prompt_asks_for_the_note_by_its_heading() -> None:
    assert HEADING in ask()
    assert "at most 150 words" in ask()
