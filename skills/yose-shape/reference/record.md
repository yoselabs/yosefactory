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
| `decisions[].kind` | `default` (ticket proceeds, open to veto) or `ask` (gates tickets until he answers). |
| `decisions[].class` | `none` or a costly class: `money`, `outside`, `authority`, `irreversible`, `data-shape`, `contract`, `time`, `target`. A costly class or `undo: high` must be `ask`. |
| `decisions[].heard` | A paraphrase of what he said on this point, never a quote. Empty when he said nothing. |
| `decisions[].options` | At least two. `chose` names one. Question and labels are 25 words or fewer. |
| `tickets[].type` | `feature`, `bug`, `research`, `chore`. |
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

## What the gate says

Malformed (the shaper fixes it): `shape`, `source`, `quote`, `coverage`, `acceptance`, `reference`, `cycle`, `size`,
`decision`. Then each ticket is `ready` or `held` (naming the questions it waits on), and the digest is printed.
The gate checks form. It cannot tell a wrong reading of his intent from a right one; the read-back in the digest
is there for that.
