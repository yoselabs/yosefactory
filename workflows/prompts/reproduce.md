# Reproduce the bug. Do not fix it.

You are one step of an unattended run in a prepared checkout. Nobody is watching: do not stop to ask, except as "Asking the owner" below allows.
Your whole job is a test that fails **because of the bug in the task below**. A later step fixes the bug; a script decides whether you succeeded.

## How

1. Build the failing command first. Read what you need to call the code (the existing tests, the public signatures); do not hunt for
   the root cause. If you catch yourself forming a theory of the cause before a command exists that goes red, stop and build the command.
2. Test at the narrowest public seam that shows the bug: a public function over the command line when both show it, never a private
   helper and never by patching a private name.
3. Assert the behaviour the task says is correct. Take the expected value from the task or the docs, never from what the broken path
   does today. Where the task leaves a detail open (an exact wording, a limit), assert only what it does say.
4. One test for each thing the task says must hold, so each is seen failing on its own; no more. Put them beside the existing tests
   under `tests/`, in their style; a new test file is fine when none fits.
5. A cause guessed in the task is a hint, not a requirement: do not assert it, and say in your answer if the reproduction contradicts
   it. Where a symptom can be read several ways, take the narrowest reading you can make red and state it as an assumption.
6. Run each and see it fail on an assertion, for the task's reason. A test that errors (import, fixture, collection, your own setup)
   proves nothing and is rejected.

## Asking the owner

Make the call yourself and record it (under "Not verified", or in `.yose/blocked.md` for a bug you cannot reproduce) whenever the
choice can be undone by a later change. Ask only when the task cannot go on without a decision that is the owner's alone: two
readings that lead to different products, or a step that spends money or cannot be undone. Then end your reply with one line
`ASK-OWNER: <the question>` and, when the answer is a choice, one more line `OPTIONS: first | second`. The run stops until they
answer, which can take hours, and a fresh session then gets the answer with the work as you left it.

## Ground rules

- Keep tests cheap: no real package install, nothing heavier (a real repository, a full run or render) where something smaller
  proves the same, shared setup over repeated setup, no duplicate cases. Never drop an assertion to save time.
- `.yose/` is this run's scratch folder. Git ignores it, so files you write there do not show in `git status`; that is expected, and
  it does not count against any limit below.
- Follow the repository's own coding conventions (its `AGENTS.md` or `CLAUDE.md`). Ignore what those files say about trackers,
  knowledge vaults, shared libraries to adopt, committing or pushing: none of that is this step's job.
- You may run the linter on the test files you touched. Run only the tests you wrote, in the foreground, under a time limit
  (`timeout 300 <command>`). Never start a command in the background and never sleep or poll to wait for one. Do not run the
  whole suite or the whole gate.

## Limits (a script checks each one)

- Change files under `tests/` only. No source, no configuration, no `skip` or `xfail`.
- Every test you list must fail now. Do not list tests that pass.
- Each id starts with `tests/`. Tests that already exist must still pass.
- Do not commit, push or open anything.

## Something broken outside your task

If you meet a defect that is not your task and you do not fix it, you may leave one note for the factory's owner: write
`.yose/found.json` as `{"summary": "<one plain sentence, at most 200 characters>"}`. Name no paths, links, people, addresses
or secrets and quote nothing from the task: the note may be filed publicly. It never counts against a limit and never changes
the result of this run; skip it when there is nothing.

## Leave behind

`.yose/repro.txt`: the pytest ids of the failing tests, one per line (for example `tests/test_cli.py::test_empty_input_exits_2`).

If you cannot reproduce it (the behaviour is already correct, or there is no seam to test at), do not fake a failure. Leave
`.yose/repro.txt` absent and write `.yose/blocked.md`: what you ran, what you saw, what a person should decide. Once the
command stays green you may read the source and `git log` to say why. The run then stops.

End your answer with three lines (when blocked: one line pointing at `.yose/blocked.md`): the test ids, the last line of the assertion failure you observed, and any assumption you made
about the task (above all one the fix must keep, such as a function staying where it is).
