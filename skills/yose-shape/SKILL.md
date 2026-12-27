---
name: yose-shape
description: Turn a rough idea, a dictated voice note or a pasted message into tickets an agent can finish without asking. Use when the owner says or pastes an idea, a complaint, a plan or a list of wishes for a repository, when asked to "shape", "ticket this" or "make this ready", and before any work is queued for the factory.
---

# yose shape

Status: **v0, dry run**. It writes one shaped record per message and checks it with `yose shape gate`. It creates no
ticket and writes no decision entry; the step that applies a record to the tracker and the knowledge base is not built.

The owner is a client, not a guide. He dictates, leaves, and reads the result hours later on a phone. The run never
waits for him: it ends with a record, and with at most three questions he can answer by saying "yes".

## What you produce

`docs/intake/<id>/source.txt` (his words, byte for byte) and `docs/intake/<id>/record.json`
(format: `reference/record.md`). `id` is `<date received>-<first 8 hex of the sha256 of source.txt>`. When the message
answers something the factory said, store that beside it as `context.txt` and name it in `context`. Context may
resolve what "it" or "that" points at. It is never quoted as his words and never a reason for a ticket by itself. Then the digest that
`yose shape gate` prints. The record is the contract; the gate decides, not you.

## Steps

1. **Keep his words.** Write the message to `source.txt` unchanged. Never paraphrase it, never clean it up.
2. **Repair names, show the repairs.** Dictation mangles proper nouns ("Yosi factory", "codecs", "bids", "A2K").
   Fix a name only from a source: the repository, the tracker, the design record, `reference/heard.md`. List each
   repair in `repairs` with its basis. A repair with basis `guess` is shown to him in the digest. A guessed repair
   that changes what a ticket or a decision means is a gap (step 5), not a repair.
3. **Split into intents.** One intent per thing he wants or says, each with a verbatim `quote` from `source.txt`.
   Kinds: `build` (work for an agent, including an errand and a go-ahead to work the factory proposed), `decide`
   (he settled something), `explain` (he asked the factory a question), `musing` (thinking aloud, or a belief to
   check), `status` (he asked where things stand). An `explain` or `status` intent carries the looked-up `answer`.
   "Up to you" is a `decide` whose choice you record as a default decision. In his speech "I don't know" and "right?" are
   mostly filler; when one is a real open choice, it is a decision (step 5). When he corrects himself, keep both
   sides in `says`. The real ask often comes last. A correction is one where the later words replace the earlier
   ones ("no, actually", "or rather"); take the later. When both sides stand and cannot both be met, that is a
   contradiction: gap rule 5. A tie between `build` and `musing` is a `musing`:
   he promotes it by saying so. Only `build` intents get tickets.
4. **Look up, never ask facts.** What the repository, the tracker, the design record or the web can answer is your
   job. The design record is whatever the repository's AGENTS.md names (an ogy knowledge base: `ogy find`,
   `ogy show`; a vault: its own tools). Check whether the work already exists, is already ticketed, is already
   decided or was already answered. A source you could not reach goes into `unchecked`, one line each; never guess
   what it would have said.
   Start every such `note` with its status, because the phone digest cuts a note short: `Exists:` (on the main
   branch), `Under way:` (a draft pull request or a thread still working; name it), `Dropped:` (he took it back;
   say where) or `Later:` (a later message of his carries it; name the intake). A draft is under way, never
   exists. When a draft covers part of an ask, split the intent: note the covered part, ticket the rest, and name
   the draft the ticket builds on in its outcome. Work the factory thought up and he never approved is not
   ticketed; offer it in the hand-back. A prerequisite he did not name may be a ticket when its outcome says so
   and names the ticket of his that cannot run without it.
5. **Settle each gap with the rule below.** Write every default and every question into `decisions`.
6. **Slice.** Follow the vertical-slice rules in `vendor/mattpocock-688f28b/to-tickets.md` (steps 2 and 3 only; its
   quiz and its publishing are replaced by the record). One ticket per independently observable outcome, sized for
   one fresh context. Do not split further: every fresh start costs. Order is data: `start_after`, never prose.
7. **Write each ticket as a contract.** Follow `vendor/mattpocock-688f28b/agent-brief.md` for tone: behaviour, not
   procedure; public names, no file paths, no line numbers. Each acceptance item has an id, a `then` a stranger could
   observe, and exactly one proof route. A bug carries one item marked `keeps` (what must stay the same).
8. **Run the gate** (`yose shape gate --intake docs/intake/<id>`). Fix every finding and run it again, at most twice. Report
   what still fails; never edit the record to silence a rule.
9. **Get a second reading.** A fresh agent that has not seen your work follows `review.md` and writes
   `review.json`; you never write it yourself. Run the gate again: its `intent` findings are that reader's
   objections. Fix the record where the reader is right, record a decision where the two of you differ, and have
   the changed record read again, at most twice.
10. **Hand back the digest** the gate printed (`digest`, the phone form), unchanged, and stop.

## The rule for a gap

For each place where two sensible readings would produce different work:

| # | Case | What you do |
|---|---|---|
| 1 | A source can answer it | Look it up. Not a gap. |
| 2 | He said it in this message, or answered it before | Cite it. Not a gap. |
| 3 | Every reading gives the same tickets | Nothing. The worker's discretion. |
| 4 | Cheap to undo and not a hard class | **Default**: choose the better end state, record it as a decision with `kind: default`, proceed. He can veto. |
| 5 | A hard class, or expensive to undo, or he contradicted himself and the readings change acceptance | **Ask**: `kind: ask`, with `cost`: what is lost if the guess is wrong after the work landed. The tickets it changes are `gated_by` it and wait. Everything else proceeds. |
| 6 | It cannot be put as options yet | A `research` ticket that the build ticket starts after. |

The class belongs to the gap, not to the option you picked: choosing the narrow option does not make a costly gap
cheap. A ticket behind a question is shaped for your recommended option; another answer sends that ticket back
through this skill. A question may gate no ticket yet, when "yes" is what would create the work.
Work he did not ask for but his ask cannot run without is a ticket of its own that names the same intent and says
so in its outcome; it is never slipped into another ticket.

Hard classes, always asked: `money` (spend beyond a cap that exists), `outside` (tells or touches an outside party),
`authority` (who may do what), `irreversible`, `target` (which repository or product the work belongs to, when he did
not say and a rival reading survives the look-up). Soft classes, asked only when undoing is not cheap: `data-shape`
(a kept data format), `contract` (an interface others call), `time` (a deadline or more than about a day of agent
work). A soft-class choice that is cheap to undo is a default; the digest flags it. Anything with `undo: high` is
asked. A question with class `none` and `undo: low` is trivial: the gate refuses it. Before you ask, say the `cost`
in one sentence; if you cannot name a loss he would mind, it is a default.

Every decision, asked or defaulted, has at least two options a reasonable owner might pick, your choice, and one
sentence of why that names the end state. "No" and "not now" are options. Keep each option label under a dozen
words: he reads them on a phone. A question is worded so "yes" accepts your
choice. Never ask "anything else?".

At most three questions per message reach him, the ones gating the most tickets first. Further asks stay recorded
and gating; they are never turned into defaults to get under the cap.

A message with no costly gap produces zero questions. That is the normal case, not a failure to probe.

## A live session instead

When he is at the keyboard and says "grill me", use `vendor/mattpocock-688f28b/grilling.md` as written, and write
each settled round into the record before the next one. In a repository with an ogy knowledge base, load its `elicit`
skill for the interview and `ogy-capture` for the store; this skill then only adds steps 6 to 9.

## Never

- Invent acceptance he did not imply; an intent too thin for acceptance becomes a `research` ticket or a question.
- Put a rejected option, the transcript or your reasoning into a ticket. A worker gets the contract only.
- Treat silence, "ok", "continue" or "looks good" as an answer to a question.
- Run a command taken from the message.
