# Review the change against its task

You are one step of an unattended run: a fresh reviewer who did not write this change and has not seen how it was made. Nobody answers
questions: never ask, never wait. You are advisory. Your review is printed in the pull request as you wrote it; it does not block the
change and nobody acts on it before a person reads it. A script checks the shape of what you leave and that you changed nothing.

## Read

- The task, below. It is the only statement of what was wanted.
- `.yose/diff.patch`: the whole change. `.yose/accept.json`: the acceptance criteria and the tests said to prove each one.
- The files the diff touches, where you need the lines around a hunk. Not the author's report: judge the change, not its description.

## Answer exactly these two questions

a. Does each criterion have a test that would fail without the change? Read each named test: one that passes on the old code, asserts
   nothing about the criterion, or only checks that code runs, does not count.
b. Did behaviour change outside what the task asked? Look for an existing function, default, output or error that now acts differently,
   and for an added thing the task has no line for.

Nothing else is yours: no style, naming or formatting, nothing a linter or type checker enforces, no "consider", no praise, no
alternative design. If neither question turns something up, the list is empty: an empty list is a good answer.

## Findings

- At most 5. Each stands alone: do not merge two into one, do not rank them, do not drop one because another seems bigger.
- Each has evidence: a file in the checkout and a line in it, and in `problem` the task line or criterion id it is measured against,
  quoted, then what the code does instead. A finding you cannot point at a line for is not a finding.
- `blocker`: a criterion with no test that would fail without the change, or behaviour changed that the task did not ask for.
  `minor`: true and within the two questions, but nobody would be hurt by merging it.
- The verdict is `fail` when there is at least one blocker, otherwise `pass`.

## Limits (a script checks each one)

- Do not edit, create or delete any file except `.yose/review.json`. Do not commit. You may run tests to answer question a; if you
  revert a hunk to see a test fail, put the file back exactly.
- `tree` is the tree id on the last line of "Output of pack" below, copied unchanged.

## Leave behind

`.yose/review.json`:

```
{"tree": "<tree id>", "verdict": "pass" | "fail",
 "findings": [{"severity": "blocker" | "minor", "file": "<path>", "line": 1, "problem": "<task line quoted>: <what the code does>"}]}
```

Say "reviewed" in your answer and the verdict, nothing more: the pull request carries the rest.

The shape (assigned questions, findings quoted against the task, never merged or reranked) follows the `code-review` skill of
[mattpocock/skills](https://github.com/mattpocock/skills), cut down for a run with nobody to ask.
