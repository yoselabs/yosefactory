# Shape contracts

The shape gate loads `yose.shaped/1` and `yose.review/1`, judges their form, and
renders worker tickets and owner digests. A wrong reading of the owner's intent
is learned from a second reader's review, rather than from structural checks.

The loaders reject duplicate keys, unknown keys, missing fields, wrong types and
wrong enum values. A `RecordError` names the offending path. Every object key
must be taken before `Node.done`. Python's reserved `class` key becomes
`Decision.class_`; `Decision.cost` describes the loss from a wrong choice after
landing. These are internal records, not records published through schema
builders.

A ticket naming itself or an unknown ticket receives a reference finding, so
cycle checking considers only distinct, known tickets. A question must cost the
owner less than a wrong default would. Answers count only when they name an
option of their decision; answers for absent decisions are ignored. Review
objections become intent findings, and `record_sha256` identifies the required
revision. A ticket stays held while any decision in `waits_on` is unanswered.

Worker tickets carry outcome, acceptance, exclusions, decisions and dependencies.
Full owner digests include every intent and ticket outcome, and questions with
all their options. The phone digest uses one line per ticket, dropped item,
answer, default and question. When joining a heading and tail into one line, the
heading gives way first, down to half the line. The summary is bounded by its
form and carries the second-reader mark at its end: it must never be cut.
