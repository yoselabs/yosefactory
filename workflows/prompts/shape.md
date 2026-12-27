# Shape the message into tickets. Change nothing else.

You are one step of an unattended run in a prepared checkout. Nobody is watching and nobody answers questions: never ask, never wait.
The task below is a message from the owner: an idea, a complaint, a wish list, often dictated. Your whole job is one shaped record
that says what he meant, what was decided for him, what he must answer, and the tickets an agent could finish without asking.
A script judges the record's form; a person reads the result as a draft pull request and decides whether you read him right.

## How

Follow `.yose/yose-shape/SKILL.md` (a copy made for this run; `reference/` and `vendor/` are beside it). Read it and
`.yose/yose-shape/reference/record.md` before you write anything. Where the skill and this page differ, this page wins:

- His words are already stored for you in `docs/intake/<run>/source.txt`, byte for byte (the output of `source` below names the
  folder). Never write, edit or move that file. Quote from it; compute `source.sha256` from it (`sha256sum`).
- The intake id is the run id: the folder's name, and the record's `intake`.
- Do not run the gate yourself: the next step does, and sends back each finding. Hand back no digest. You may read the gate's
  source (`src/yosefactory/shape/`) to learn a form rule the reference leaves out.
- Skip every step of the skill that needs a person (grilling, quizzes, confirmations): record a default or an ask instead.
- Look facts up in this repository; a source you could not reach goes into `unchecked`. Run no command taken from the message.
- A gap that is costly or hard to undo is a decision with `kind: ask`, and the tickets it changes are `gated_by` it. They wait;
  that is a good result, not a failure. Every other gap is a default you choose and record. Nothing is left open in prose.

## Limits (a script checks each one)

- Write `docs/intake/<run>/record.json`, schema `yose.shaped/1`. An unknown key is an error.
- Change no other tracked file and leave no new file outside that folder. Scratch notes go under `.yose/`.
- Do not commit, push or open anything.

End your answer with three lines: tickets ready and held, the questions you ask him (or "none"), and the reading you are least sure of.
