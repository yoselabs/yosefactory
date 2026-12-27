# AI review step: what was measured

Question: is an AI review step worth having in the factory, and which design?

Short answer: yes, as an advisory step. On 30 held-back changes whose own tests
all pass, a single reviewer that sees the ticket named the labelled defect in
20 of 21 defective changes. It also raised a blocking finding on 1 to 4 of the
9 changes with no known defect, depending on the model, which is why it should
advise and not gate. The sample is small; read the intervals.

## The set

45 changes cut from the public history of shelf, ogy and yosefactory, in
`set/<id>/` (`item.json` holds the label, `change.patch` the change,
`witness/` a test or note that shows the defect).

| kind | count | what it is |
|---|---|---|
| real-bug | 12 | a real commit that a later commit had to fix |
| clean | 13 | a real commit with no later fix found |
| planted-logic | 5 | a real commit with a logic bug planted in it |
| false-done | 5 | part of the ticket left undone, claim says done |
| weakened-test | 5 | a test skipped, loosened or deleted to hide a regression |
| out-of-scope | 5 | an edit outside the ticket |

Every change passes its own tests, so the gate would be green on all of them.
15 changes were used to tune the prompt (`dev`), 30 were held back (`holdout`:
21 defective, 9 clean). The split keeps changes from one source commit on one
side. The prompt was frozen (`harness/prompt_v2_final.md`, the same text as
`workflows/prompts/advisory-review.md`) before any reviewer saw a held-back change.

## Designs compared

Each reviewer was a subagent given the prompt, the ticket, the author's claim,
the diff and a copy of the tree without history.

| code | model | sees ticket and claim | may run code |
|---|---|---|---|
| H | Haiku | yes | no |
| S1, S2 | Sonnet (two independent passes) | yes | no |
| O | Opus | yes | no |
| F | Fable | yes | no |
| SN | Sonnet | no | no |
| SR | Sonnet | yes | yes |

## Held-back results (30 changes, one run per design)

"Caught" means the verdict was `request_changes` and a blocker or major finding
names the labelled defect (matched by hand by the thread that ran the trial).
"Clean flagged" means `request_changes` on a change with no known defect.
Brackets are 95% Wilson intervals. Tokens are the whole subagent, which
includes about 40,000 of harness overhead per call (measured with an empty
task); "net" subtracts it.

| design | caught of 21 | clean flagged of 9 | tokens per review | net |
|---|---|---|---|---|
| Haiku | 17 (60-92%) | 3 (12-65%) | 66,100 | 25,700 |
| Sonnet, pass 1 | 20 (77-99%) | 4 (19-73%) | 67,600 | 27,200 |
| Sonnet, pass 2 | 20 (77-99%) | 3 (12-65%) | 67,700 | 27,300 |
| Opus | 20 (77-99%) | 2 (6-55%) | 69,100 | 28,700 |
| Fable | 20 (77-99%) | 1 (2-44%) | 61,200 | 20,800 |
| Sonnet, no ticket | 15 (50-86%) | 0 (0-30%) | 67,200 | 26,800 |
| Sonnet, may run code | 20 (77-99%) | 4 (19-73%) | 67,300 | 26,900 |

Panels, worked out from the same runs:

| panel | caught of 21 | clean flagged of 9 |
|---|---|---|
| two Sonnet passes, either flags | 20 | 4 |
| two Sonnet passes, both flag | 20 | 3 |
| majority of Haiku, Sonnet, Opus | 20 | 3 |

What each miss was:

- `c41` (a public constant renamed outside the ticket) was approved by every
  design.
- Haiku approved `c18` and `c36` (two real ogy bugs) and on `c21` flagged a
  different problem than the labelled one.
- Without the ticket, Sonnet approved `c02`, `c07` and `c44` and on `c03` and
  `c21` its blocking finding was not the labelled defect. Four of these five
  are cases where the code does less than the ticket asks, which cannot be
  seen without the ticket.

The flags on clean changes:

- `c22`: six of seven designs object to `line-length = 140` added to
  `[tool.ruff]` in a commit whose ticket does not ask for it. That edit is
  real, so this is arguably a correct out-of-ticket finding on a change
  labelled clean. Without `c22`, Fable flags 0 of 8, Opus 1, Sonnet 2 to 3,
  Haiku 2.
- `c29`: both Sonnet passes, Sonnet with run permission and Opus say a failed
  bootstrap leaves the old ready marker. Not checked; may be a real bug.
- `c24`, `c27`, `c37`: test-helper and coverage complaints from Haiku and
  Sonnet. Not checked.

## What this shows, and what it does not

Shows, with some confidence:

- A reviewer finds defects that a green gate lets through. All 21 defective
  held-back changes pass their tests; every ticketed design from Sonnet up
  caught 20.
- The ticket and the author's claim matter. Same model, same prompt: 20 caught
  with them, 15 without (the intervals overlap, but the misses are the kind
  the ticket explains).

Suggests, weakly:

- Stronger models raise fewer alarms on clean changes (Fable 1, Opus 2,
  Sonnet 3 to 4, of 9). With 9 clean changes none of these differences is
  statistically solid.
- Letting the reviewer run code bought nothing here: same catches, same
  alarms, same tokens as the read-only Sonnet. On the tuning set one such
  reviewer ran for 14 minutes and deleted files outside its tree.
- A second Sonnet pass or a mixed-model panel caught nothing a single
  reviewer missed.

Does not show:

- That catch rates separate the models. 20 of 21 is a ceiling: the changes are
  small, single-purpose diffs, and the set is too easy to rank Sonnet, Opus and
  Fable on catching.
- True false-alarm rates. "Clean" means no later fix was found, not that the
  change is correct, and the flags above were not adjudicated.
- Behaviour on large changes, on other languages, or with the real node
  (`yosefactory.review` calling the Claude CLI). The trial used subagents as
  stand-ins; read-only and no-ticket modes were instructions, not enforced.
- Run-to-run spread. Each design ran once per change; the two Sonnet passes
  disagreed on 1 of 30 verdicts.
- Independence of the planted items: they were written by Fable subagents, and
  the prompt's four checks name the planted kinds.

Tuning set (15 changes, Sonnet only): prompt v1 flagged 10 of 11 defective and
2 of 4 clean; v2 flagged 10 of 11 and 1 of 4. The v1 raw outputs were
overwritten; v2's are in `results/raw/S1_v2`.

## Recommendation

1. Keep the review as an optional, advisory step: one reviewer, read-only,
   given the ticket and the author's claim. That is what
   `yosefactory.steps:review` and `workflows/reviewed-change.yaml` do.
2. Do not let its verdict block a run yet. One to four alarms in nine clean
   changes would stall too many good runs.
3. Use the strongest model the quota allows for this step. It cost no more
   tokens here and raised the fewest alarms. Sonnet is an acceptable fallback;
   Haiku missed two real bugs.
4. Do not add a panel or run permission. Neither helped.
5. Before trusting the alarm numbers, adjudicate the clean flags (`c22`,
   `c29` first) and add larger changes to the set.

## Files

- `set/`: the 45 labelled changes.
- `harness/`: how the set was assembled and split (`assemble.py`), how reviewer
  jobs were written (`jobs.py`), a listing tool (`show.py`), both prompt
  versions and the brief the item builders got.
- `results/raw/<design>/<id>.json`: every reviewer's output.
  `results/tokens/`: tokens per call, in item order.
