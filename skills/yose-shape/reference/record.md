# The shaped record (`yose.shaped/1`)

One JSON file per message: `docs/intake/<id>/record.json`, beside `source.txt`. JSON, not YAML and not Markdown: a
ticket parsed back out of prose loses fields. An unknown key is an error. Ids are unique inside the record.

```json
{
  "schema": "yose.shaped/1",
  "intake": "2026-12-27-a3f9c21e",
  "repo": "yoselabs/yosefactory",
  "source": {"file": "source.txt", "sha256": "<64 hex>"},
  "context": "context.txt",
  "unchecked": ["tracker: bd is not installed here, so nothing was checked for existing tickets"],
  "repairs": [
    {"heard": "codecs", "meant": "Codex", "basis": "reference/heard.md"}
  ],
  "intents": [
    {"id": "I1", "kind": "build", "quote": "when a run dies I want to see which step it died on",
     "says": "A failed run names the step that failed."},
    {"id": "I2", "kind": "explain", "quote": "is it because beads are too slow",
     "says": "Asks whether speed is why the journal is not kept in beads.",
     "answer": "No. The journal needs one row per step that a resume can look up; no timing was measured."},
    {"id": "I3", "kind": "musing", "quote": "maybe a dashboard one day",
     "says": "A dashboard, some day.", "note": "Recorded, no ticket."}
  ],
  "decisions": [
    {"id": "D1", "kind": "default", "class": "none", "undo": "low", "intents": ["I1"],
     "says": "Where does a failed run name its step?",
     "heard": "Wants to see it; did not say where.",
     "options": [
       {"id": "run-result", "label": "In the result the run verb returns."},
       {"id": "status-verb", "label": "In a separate status verb."}
     ],
     "chose": "run-result",
     "why": "The result already carries the failed node, so one reader gets one more field."}
  ],
  "tickets": [
    {"key": "T1", "title": "Name the failed step in a run's result", "type": "feature", "size": "s",
     "intents": ["I1"],
     "outcome": "A run that stops on a failed gate returns the name of the gate step that failed.",
     "area": "runner gate handling",
     "names": ["RunResult.failed_node"],
     "acceptance": [
       {"id": "A1", "given": "a gate whose second step fails", "when": "the run ends",
        "then": "the result names that step and its exit status",
        "proof": {"kind": "new-test", "ref": "a runner test with a two-step gate whose second step fails",
                  "observes": "the second step's name in the result"}}
     ],
     "non_goals": ["Live progress while the gate runs."],
     "rests_on": ["D1"], "gated_by": [], "start_after": []}
  ]
}
```

## Fields

| Field | Rule |
|---|---|
| `source.sha256` | Digest of `source.txt` as stored. The gate recomputes it. |
| `context` | Optional. The file holding what the factory said before this message. |
| `unchecked` | Optional. Sources that could not be reached, one line each. Shown to the owner. |
| `repairs[].basis` | Where the correction comes from, or `guess`. Guesses are shown to the owner. |
| `intents[].kind` | `build`, `decide`, `explain`, `musing`, `status`. |
| `intents[].quote` | His exact words, found in `source.txt` (runs of whitespace count as one space). |
| `intents[].note` | Required when a `build` intent has no ticket: why (already exists, already ticketed, dropped). |
| `intents[].answer` | Required on `explain` and `status`: the looked-up answer, short. |
| `decisions[].intents` | At least one. |
| `decisions[].undo` | `low`, `medium`, `high`: the cost of reversing the choice after the work landed. |
| `decisions[].kind` | `default` (ticket proceeds, open to veto) or `ask` (gates tickets until he answers). See the stakes test below. |
| `decisions[].class` | `none`, a hard class (`money`, `outside`, `authority`, `irreversible`, `target`) or a soft class (`data-shape`, `contract`, `time`). |
| `decisions[].cost` | What is lost if the choice turns out wrong after the work landed; one short sentence. Required on `ask`, optional on `default`. |
| `decisions[].heard` | A paraphrase of what he said on this point, never a quote. Empty when he said nothing. |
| `decisions[].options` | At least two. `chose` names one. Question and labels are 25 words or fewer. |
| `tickets[].type` | `feature`, `bug`, `refactor` (no behaviour change), `research`, `chore`. A `bug` and a `refactor` carry at least one acceptance item marked `keeps`. A run started for a ticket gets a `type: <type>` line in its task text, which is what the workflow chooser reads. |
| `tickets[].size` | `s` or `m`. Larger work is split. |
| `tickets[].repo` | Optional. Set when the work belongs to another repository than the record's. |
| `tickets[].area` | A component in words. Advisory. No file list: git shows what changed. |
| `tickets[].names` | Public names the work is bound to (types, verbs, config keys). May be empty. |
| `acceptance[].id` | Unique inside its ticket. |
| `acceptance[].proof.kind` | `new-test` (`ref` says what the test sets up, `observes` what it sees), `existing-check` (`ref` names a check or test that exists), `command` (`ref` is the command, `observes` what it prints), `owner-look` (only for `research`). |
| `acceptance[].keeps` | `true` on an item that states what must stay the same. A `bug` has at least one. |
| `rests_on` | Default decisions the ticket was shaped on. A veto later files a follow-up. |
| `gated_by` | Ask decisions that must be answered before the ticket may start. The ticket is shaped for the recommended option; another answer reshapes it. |
| `start_after` | Keys of tickets that must be finished first. No cycles. |

## The stakes test: ask or default

A question costs him attention; a wrong default costs what `cost` says. The gate enforces which one a decision is.

| `class` | `undo` | Must be |
|---|---|---|
| hard (`money`, `outside`, `authority`, `irreversible`, `target`) | any | `ask` |
| any | `high` | `ask` |
| soft (`data-shape`, `contract`, `time`) | `medium` | `ask` |
| soft | `low` | `default`; the digest flags it with `! ` |
| `none` | `medium` | either |
| `none` | `low` | `default` |

Findings: `class <c> must be asked`, `undo high must be asked`, `trivial question: make it a default`, `ask without cost`
(an `ask` whose `cost` is missing or empty).

## The intent review (`yose.review/1`)

Optional: `docs/intake/<id>/review.json`, written by a fresh agent that read `source.txt` and `record.json` and nothing
else. Loaded as strictly as the record: an unknown key, a missing field or a wrong enum value is refused. All four lists
are required; `missed` may be empty.

```json
{
  "schema": "yose.review/1",
  "intake": "2026-12-27-a3f9c21e",
  "record_sha256": "<64 hex of record.json as reviewed>",
  "asks": [
    {"id": "R1", "quote": "when a run dies I want to see which step it died on",
     "says": "A failed run names the step that failed.", "kind": "build"}
  ],
  "tickets": [{"key": "T1", "verdict": "matches", "asks": ["R1"], "why": "The result names the failed step."}],
  "missed": [{"ask": "R4", "why": "No ticket, note or answer covers it."}],
  "decisions": [{"id": "D1", "verdict": "fine", "why": "Cheap to move later."}]
}
```

| Field | Rule |
|---|---|
| `intake` | The record's `intake`. |
| `record_sha256` | Digest of the `record.json` bytes reviewed. A record edited after the review needs a new review. |
| `asks[]` | What the reviewer heard, on his own reading. `quote` is found in `source.txt` like an intent's. `kind` as `intents[].kind`. Ids unique. |
| `tickets[]` | One per ticket of the record, by `key`. `verdict`: `matches` (names at least one known ask in `asks`), `distorts`, `not-asked`. `why`: one sentence. |
| `missed[]` | An ask that no ticket, note or answer covers. |
| `decisions[].verdict` | `fine`, `should-ask`, `should-default`, `wrong-pick`. |

Every objection is a finding of rule `intent`: another intake, another revision, a quote not in the source, a ticket
without a verdict or an unknown ticket key, each `distorts` and `not-asked` (the reviewer's `why`), each `missed`, each
decision verdict other than `fine` (`<verdict>: <why>`), a `matches` naming no ask or an unknown one. A review that
does not load is one `intent` finding at `review.json`, and the record counts as not reviewed.

## What the gate says

Malformed (the shaper fixes it): `shape`, `source`, `quote`, `coverage`, `acceptance`, `reference`, `cycle`, `size`,
`decision`, `intent`. Then each ticket is `ready` or `held` (naming the questions it waits on). The verb returns
`ok`, `reviewed`, `findings`, `tickets`, `asked`, `parked`, `digest` and `full_digest`.
The gate checks form. A wrong reading of his intent it learns only from `review.json`; without one the digest says
`NOT checked by a second reader.`

## The two digests

`digest` is the phone form: every line but the summary cut to 110 characters (a cut line shows `…`; the part after
`Why:`, `->`, `(needs` or `(+n more)` is kept when it fits in half the line), empty sections left out.

```
NOT READY: 1 findings
decision D4: ask without cost
Heard 14 things. 5 tickets: 3 ready, 2 waiting. 4 decided for you. 2 questions. Checked by a second reader.
Ready:
T1 Name the failed step in a run's result
   Done when: the result names that step and its exit status (+1 more)
Waiting:
T3 Keep the journal in one file (needs D2, D5)
Not ticketed:
I5 A dashboard for runs. Why: Already ticketed as yf-12.
Answers:
I2 No. The journal needs one row per step that a resume can look up.
Decided for you (say "no D1" to change):
! D3 Which name does the new field get? -> steps
D1 Where does a failed run name its step? -> In the result the run verb returns.
Questions (say "yes" to take mine):
D2. Keep the journal format as it is?
   Mine: Keep it. Or: B Change it; C Not now
Also waiting, not asked yet:
D6 Which repository gets the dashboard?
Guessed names: bids -> beads; shelve -> shelf
Could not check: tracker: bd not reachable
```

- Summary line ends `Checked by a second reader.` with a review and no `intent` finding, `NOT checked by a second
  reader.` without a review, and neither when the review objects.
- `Ready`: title, then the first acceptance item's `then`. `Waiting`: the unanswered questions it needs.
- `Not ticketed`: every `build` intent without a ticket, with its `note`. This is the dropped-work list.
- `Answers`: `explain` and `status` intents. `musing` and `decide` intents are in `full_digest` only.
- `! ` marks a default with a soft class; those lines come first.
- A question lists his option first as `Mine`, the others lettered from `B` in record order.

`full_digest` is the long form: every intent with its kind, note and answer, every ticket's outcome, each question
with all its options and the reason for the recommended one.

## What else the gate refuses

So that nobody has to read the gate's code to pass it:

- A `then` that holds one of: works, working, properly, correctly, as expected, good, nicely, appropriate,
  appropriately, etc, looks right. Say what a stranger would observe.
- A ticket whose rendered body is longer than 60 lines. Split it.
- A machine-local path anywhere in a ticket: `/Users/`, `/home/`, `~/`, `C:\`. Name the thing, not where it lies
  on one machine.
- A question or an option label longer than 25 words.
- `names` holds public names a worker will meet or create. A name that does not exist yet is allowed: say in the
  outcome that the ticket introduces it.

The gate's exit status is 0 whenever it could judge the record; read `ok` in its output. It compares the record's
`source.sha256` with the `source.txt` beside it, so a caller that does not trust the folder keeps its own copy of
the message and compares that.
