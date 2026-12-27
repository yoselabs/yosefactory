"""The ticket body is the worker's contract; the digest is what the owner reads on a phone."""

from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.shape import digest, judge, load, ticket_body

if TYPE_CHECKING:
    from collections.abc import Callable

type Shaped = Callable[[dict[str, object]], str]

BODY = """\
## What to build

A finished gate node records every step the gate ran, so a run shows which check passed or failed.

Area: runner gate handling

Names: GateResult.steps

## Acceptance criteria

- [ ] A1: Given a gate whose summary has two steps, one failed, when the run ends, then the run result lists both steps with name, \
status and seconds. Proof: new-test a runner test that journals two gate steps (observes two step rows, one FAIL)

## Out of scope

- Live progress while the gate runs.

## Decisions

- D1 (default, open to veto): How does the factory learn the steps under just check? -> Read the step records the gate already writes.
"""

DIGEST = """\
Heard:
I1 build: Show each check under just check separately; one command and one configuration stay the source.
I2 musing: A generic shelf module the factory could be built from. (Recorded, no ticket.)
Tickets:
T1 [ready] Journal each gate step as its own entry
   A finished gate node records every step the gate ran, so a run shows which check passed or failed.
Decided by me, say no to change:
D1 How does the factory learn the steps under just check? -> Read the step records the gate already writes.
"""

ASK: dict[str, object] = {
    "id": "D2",
    "kind": "ask",
    "class": "data-shape",
    "undo": "high",
    "intents": ["I1"],
    "says": "Keep the journal format as it is?",
    "options": [{"id": "new", "label": "Change it."}, {"id": "keep", "label": "Keep it."}, {"id": "later", "label": "Not now."}],
    "chose": "keep",
    "why": "Old runs stay readable.",
}
SECOND: dict[str, object] = {
    "key": "T2",
    "title": "Show the steps in the status verb",
    "type": "bug",
    "size": "m",
    "intents": ["I1"],
    "outcome": "The status verb lists the steps.",
    "acceptance": [
        {"id": "A1", "then": "the steps are listed", "proof": {"kind": "command", "ref": "yose slot status"}},
        {"id": "A2", "then": "free slots print as before", "keeps": True, "proof": {"kind": "existing-check", "ref": "test_slots"}},
    ],
    "gated_by": ["D2"],
    "start_after": ["T1"],
}


def test_the_ticket_body_of_the_golden_record(shaped: Shaped) -> None:
    record = load(shaped({}))
    assert ticket_body(record, record.tickets[0]) == BODY


def test_a_body_leaves_out_empty_sections_and_names_what_it_waits_for(shaped: Shaped) -> None:
    record = load(shaped({"decisions.1": ASK, "tickets.1": SECOND}))
    assert ticket_body(record, record.tickets[1]) == (
        "## What to build\n\nThe status verb lists the steps.\n\n"
        "## Acceptance criteria\n\n"
        "- [ ] A1: Then the steps are listed. Proof: command yose slot status\n"
        "- [ ] A2: Then free slots print as before. Proof: existing-check test_slots Must stay the same.\n\n"
        "## Decisions\n\n- D2 (waits for the owner): Keep the journal format as it is?\n\n"
        "## Blocked by\n\n- Journal each gate step as its own entry\n"
    )


def test_the_digest_of_the_golden_record(shaped: Shaped, source_text: str) -> None:
    record = load(shaped({}))
    assert digest(record, judge(record, source_text)) == DIGEST
    bare = load(shaped({"tickets": [], "intents.0.note": "Dropped."}))
    assert "stay the source. (Dropped.)\nI2 musing" in digest(bare, judge(bare, source_text))


def test_the_digest_asks_with_the_choice_first_and_shows_guesses(shaped: Shaped, source_text: str) -> None:
    edits: dict[str, object] = {"decisions.1": ASK, "tickets.1": SECOND, "repairs.1": {"heard": "bids", "meant": "beads", "basis": "guess"}}
    record = load(shaped(edits))
    text = digest(record, judge(record, source_text))
    assert "Names I corrected by guess:\nbids -> beads\nTickets:\n" in text
    assert "codecs" not in text
    assert "T2 [waits on D2] Show the steps in the status verb (after T1)\n   " in text
    assert text.endswith(
        "Questions (say yes to accept):\n"
        "D2. Keep the journal format as it is?\n"
        "A. Keep it. (recommended: Old runs stay readable.)\n"
        "B. Change it.\n"
        "C. Not now.\n"
    )
    answered = digest(record, judge(record, source_text, {"D2": "later"}))
    assert "T2 [ready] Show the steps in the status verb (after T1)\n" in answered
    assert "Questions" not in answered


def test_the_digest_parks_what_is_over_the_cap_and_leads_with_findings(shaped: Shaped, source_text: str) -> None:
    edits: dict[str, object] = {"decisions.1": ASK, "tickets.1": SECOND, "intents.1.quote": "never said", "tickets.0.intents": []}
    edits["intents.0.note"] = "Already ticketed."
    record = load(shaped(edits))
    text = digest(record, judge(record, source_text, max_questions=0))
    assert text.startswith("NOT READY: 2 findings\nquote I2: quote is not in the source text\ncoverage T1: names no intent\nHeard:\n")
    assert "I1 build: Show each check" in text
    assert "source. (Already ticketed.)\n" not in text  # T2 still names I1
    assert text.endswith("Also waiting, not asked yet:\nD2 Keep the journal format as it is?\n")
    assert "Questions" not in text


def test_the_digest_answers_questions_and_says_what_it_could_not_check(shaped: Shaped, source_text: str) -> None:
    edits: dict[str, object] = {
        "intents.1.kind": "explain",
        "intents.1.answer": "Four of five exist on shelf.",
        "unchecked": ["tracker: bd not reachable"],
        "context": "context.txt",
        "tickets.0.repo": "yoselabs/shelf",
    }
    record = load(shaped(edits))
    text = digest(record, judge(record, source_text))
    assert "(Recorded, no ticket.)\n   Answer: Four of five exist on shelf.\n" in text
    assert text.endswith("Could not check:\ntracker: bd not reachable\n")
    assert "Repository: yoselabs/shelf\n" in ticket_body(record, record.tickets[0])
