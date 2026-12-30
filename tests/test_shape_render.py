from __future__ import annotations

from typing import TYPE_CHECKING

from yosefactory.shape import digest, full_digest, judge, load, ticket_body
from yosefactory.shape.gate import JudgeOptions
from yosefactory.shape.render import MAX_LINE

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
    "cost": "Old runs need a converter.",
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


def test_the_full_digest_of_the_golden_record(shaped: Shaped, source_text: str) -> None:
    record = load(shaped({}))
    assert full_digest(record, judge(record, source_text, options=JudgeOptions())) == DIGEST
    bare = load(shaped({"tickets": [], "intents.0.note": "Dropped."}))
    assert "stay the source. (Dropped.)\nI2 musing" in full_digest(bare, judge(bare, source_text, options=JudgeOptions()))


def test_the_full_digest_asks_with_the_choice_first_and_shows_guesses(shaped: Shaped, source_text: str) -> None:
    edits: dict[str, object] = {"decisions.1": ASK, "tickets.1": SECOND, "repairs.1": {"heard": "bids", "meant": "beads", "basis": "guess"}}
    record = load(shaped(edits))
    text = full_digest(record, judge(record, source_text, options=JudgeOptions()))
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
    answered = full_digest(record, judge(record, source_text, {"D2": "later"}, options=JudgeOptions()))
    assert "T2 [ready] Show the steps in the status verb (after T1)\n" in answered
    assert "Questions" not in answered


def test_the_full_digest_parks_what_is_over_the_cap_and_leads_with_findings(shaped: Shaped, source_text: str) -> None:
    edits: dict[str, object] = {"decisions.1": ASK, "tickets.1": SECOND, "intents.1.quote": "never said", "tickets.0.intents": []}
    edits["intents.0.note"] = "Already ticketed."
    record = load(shaped(edits))
    text = full_digest(record, judge(record, source_text, options=JudgeOptions(max_questions=0)))
    assert text.startswith("NOT READY: 2 findings\nquote I2: quote is not in the source text\ncoverage T1: names no intent\nHeard:\n")
    assert "I1 build: Show each check" in text
    assert "source. (Already ticketed.)\n" not in text, "T2 still names I1"
    assert text.endswith("Also waiting, not asked yet:\nD2 Keep the journal format as it is?\n")
    assert "Questions" not in text


def test_the_full_digest_answers_questions_and_says_what_it_could_not_check(shaped: Shaped, source_text: str) -> None:
    edits: dict[str, object] = {
        "intents.1.kind": "explain",
        "intents.1.answer": "Four of five exist on shelf.",
        "unchecked": ["tracker: bd not reachable"],
        "context": "context.txt",
        "tickets.0.repo": "yoselabs/shelf",
    }
    record = load(shaped(edits))
    text = full_digest(record, judge(record, source_text, options=JudgeOptions()))
    assert "(Recorded, no ticket.)\n   Answer: Four of five exist on shelf.\n" in text
    assert text.endswith("Could not check:\ntracker: bd not reachable\n")
    assert "Repository: yoselabs/shelf\n" in ticket_body(record, record.tickets[0])


PHONE_EDITS: dict[str, object] = {
    "intents.1": {"id": "I2", "kind": "explain", "quote": "So about the gate", "says": "Asks about the gate.", "answer": "It runs. " * 20},
    "intents.2": {"id": "I3", "kind": "build", "quote": "create more cubes", "says": "More cubes. " * 12, "note": "Exists on shelf."},
    "intents.3": {"id": "I4", "kind": "status", "quote": "which step it is on", "says": "Where is it?", "answer": "On step two."},
    "intents.4": {"id": "I5", "kind": "musing", "quote": "I don't know", "says": "Unsure."},
    "intents.5": {"id": "I6", "kind": "build", "quote": "later we could", "says": "Something later.", "note": "Dropped: no outcome named."},
    "decisions.1": ASK,
    "decisions.2": {
        "id": "D3",
        "kind": "default",
        "class": "contract",
        "undo": "low",
        "intents": ["I1"],
        "says": "Which name does the new field get?",
        "options": [{"id": "steps", "label": "steps"}, {"id": "checks", "label": "checks"}],
        "chose": "steps",
        "why": "The gate calls them steps.",
    },
    "tickets.0.acceptance.1": {"id": "A2", "then": "old runs load", "keeps": True, "proof": {"kind": "command", "ref": "yose run"}},
    "tickets.1": SECOND,
    "repairs.1": {"heard": "bids", "meant": "beads", "basis": "guess"},
    "repairs.2": {"heard": "shelve", "meant": "shelf", "basis": "guess"},
    "unchecked": ["tracker: bd not reachable", "shelf: no clone"],
}

PHONE = """\
Heard 6 things. 2 tickets: 1 ready, 1 waiting. 2 decided for you. 1 question. NOT checked by a second reader.
Ready:
T1 Journal each gate step as its own entry
   Done when: the run result lists both steps with name, status and seconds (+1 more)
Waiting:
T2 Show the steps in the status verb (needs D2)
Not ticketed:
I3 More cubes. More cubes. More cubes. More cubes. More cubes. More cubes. More cubes. … Why: Exists on shelf.
I6 Something later. Why: Dropped: no outcome named.
Answers:
I2 It runs. It runs. It runs. It runs. It runs. It runs. It runs. It runs. It runs. It runs. It runs. It runs…
I4 On step two.
Decided for you (say "no D1" to change):
! D3 Which name does the new field get? -> steps
D1 How does the factory learn the steps under just check? -> Read the step records the gate already writes.
Questions (say "yes" to take mine):
D2. Keep the journal format as it is?
   Mine: Keep it. Or: B Change it; C Not now
Guessed names: bids -> beads; shelve -> shelf
Could not check: tracker: bd not reachable; shelf: no clone
"""


def test_the_phone_digest_is_a_line_per_fact(shaped: Shaped, source_text: str) -> None:
    record = load(shaped(PHONE_EDITS))
    text = digest(record, judge(record, source_text, options=JudgeOptions()))
    assert text == PHONE
    assert max(len(line) for line in text.splitlines()[1:]) == MAX_LINE
    assert "Unsure." not in text, "a musing is in the full digest only"
    assert "I5 musing: Unsure.\n" in full_digest(record, judge(record, source_text, options=JudgeOptions()))


def test_the_phone_digest_leads_with_findings_and_parks_what_is_over_the_cap(shaped: Shaped, source_text: str) -> None:
    edits = PHONE_EDITS | {"intents.2.note": "", "intents.3.answer": "", "tickets.0.acceptance": []}
    edits |= {"tickets.1.title": "Show " + "every step " * 12}
    record = load(shaped(edits))
    text = digest(record, judge(record, source_text, options=JudgeOptions(max_questions=0)))
    assert text.startswith(
        "NOT READY: 3 findings\n"
        "coverage I3: build intent with no ticket and no note\n"
        "coverage I4: status intent with no answer\n"
        "acceptance T1: no acceptance\n"
        "Heard 6 things. 2 tickets: 1 ready, 1 waiting. 2 decided for you. 0 questions. NOT checked"
    )
    assert "Ready:\nT1 Journal each gate step as its own entry\nWaiting:\nT2 Show every step " in text
    held = text.split("Waiting:\n")[1].splitlines()[0]
    assert held.endswith("every step ev… (needs D2)"), "the title gives way, what it needs stays"
    assert len(held) == MAX_LINE
    assert all(len(line) <= MAX_LINE for line in text.splitlines()[4:])
    assert "\nI3 More cubes. More cubes. More cubes. More cubes. More cubes. More cubes. More cubes. More cubes. More cubes…\n" in text
    assert "I4" not in text.split("Answers:")[1]
    assert "Also waiting, not asked yet:\nD2 Keep the journal format as it is?\nGuessed names:" in text
    assert "Questions" not in text


def test_the_phone_digest_of_the_golden_record_omits_empty_sections(shaped: Shaped, source_text: str) -> None:
    record = load(shaped({"repairs": []}))
    assert digest(record, judge(record, source_text, options=JudgeOptions())) == (
        "Heard 2 things. 1 ticket: 1 ready, 0 waiting. 1 decided for you. 0 questions. NOT checked by a second reader.\n"
        "Ready:\nT1 Journal each gate step as its own entry\n"
        "   Done when: the run result lists both steps with name, status and seconds\n"
        'Decided for you (say "no D1" to change):\n'
        "D1 How does the factory learn the steps under just check? -> Read the step records the gate already writes.\n"
    )


def test_the_summary_line_is_never_cut(shaped: Shaped, source_text: str) -> None:
    musing = {"kind": "musing", "quote": "create more cubes", "says": "Cubes."}
    edits: dict[str, object] = {f"intents.{n}": musing | {"id": f"I{n + 1}"} for n in range(2, 10)}
    edits |= {f"tickets.{n}": SECOND | {"key": f"T{n + 1}", "title": f"Ticket {n}", "gated_by": []} for n in range(1, 10)}
    record = load(shaped(edits))
    summary = digest(record, judge(record, source_text, options=JudgeOptions())).splitlines()[0]
    assert summary == "Heard 10 things. 10 tickets: 10 ready, 0 waiting. 1 decided for you. 0 questions. NOT checked by a second reader."
    assert len(summary) > MAX_LINE
